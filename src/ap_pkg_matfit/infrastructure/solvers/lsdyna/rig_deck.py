"""시험기 덱 공용 부품(계약 stage28-tape-impact §4): 센서 단면, 충격체(팁) 재료·초기속도, 접촉·파트 세트 카드, `case.k`,
출력 채널, 잡끼리 나눠 쓰는 사본, 시험기 `*CONTROL_TIMESTEP`의 DT2MS 바꾸기.

소형충격(`chit_deck`)이 쓰고, 같은 시험기를 쓰는 다른 시험도 시험 레시피 없이 부를 수 있다: 시험기 설정(`RigConfig`)·시험기
고정 파트·충격체·제목·ID를 인자로 받는다. 실제 LS-DYNA로 확인할 점은 `chit_deck` 머리말과 같다.
"""
from __future__ import annotations

import posixpath
import re
from collections.abc import Sequence

import numpy as np

from ap_pkg_matfit.application.ports import ChannelMap, OutputMapping, SimulationCase
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.friction import friction_fields
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.domain.rig import RigConfig, RigPart, frame
from ap_pkg_matfit.domain.rig_blocks import part_volume
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.domain.tests import IMPACTOR_PRESETS, OutputRequest

from ...files.project_files import LocalProjectFiles
from .material_cards import format_field

STEEL = (7.85e-9, 2.1e5, 0.3)          # 강체 팁 E·ν(ro는 질량으로 정함)
HOURGLASS = (6, 0.1)                   # ihq, qm (stage7 변형체 임팩터와 같은 값)
SECTION_CSID = 1                       # 생성 단면 ID(= secforc ids)
_CON1 = {"x": 5.0, "y": 6.0, "z": 4.0}   # *MAT_RIGID con1(실수 필드): 충격 축 이동만 자유


def _f(v, width: int = 10) -> str:
    return format_field(v, width)


def _row(values, width: int = 10) -> str:
    return "".join(_f(v, width) for v in values)


def _hdr(names, width: int = 10) -> str:
    return "$#" + names[0].rjust(width - 2) + "".join(n.rjust(width) for n in names[1:])


def _check_lines(lines: Sequence[str], what: str) -> None:
    for ln in lines:
        if len(ln) > 80 or "\t" in ln:
            raise MatfitError(ErrorCode.CARD_INVALID, f"{what} 줄 형식 오류(80자·탭): {ln[:40]!r}…")


def _contact(kw: str, cid: int, title: str, ssid: int, msid: int, sstyp: int, mstyp: int,
             fs: float = 0.0, fd: float | None = None, dc: float = 0.0) -> list[str]:
    """접촉 카드. "fs fd dc" = 정적 μs, 동적 μd(None = μs), 감쇠 DC(단계 18 D2). TIED는 기본값(0)으로 부른다."""
    return [kw, "$#     cid  title", _f(cid) + title,
            _hdr(("ssid", "msid", "sstyp", "mstyp", "sboxid", "mboxid", "spr", "mpr")),
            _row((ssid, msid, sstyp, mstyp, 0, 0, 0, 0)),
            _hdr(("fs", "fd", "dc", "vc", "vdc", "penchk", "bt", "dt")),
            _row((*friction_fields(fs, fd, dc), 0.0, 0.0, 0, 0.0, 0.0)),
            _hdr(("sfs", "sfm", "sst", "mst", "sfst", "sfmt", "fsf", "vsf")),
            _row((1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0))]


def _part_list(sid: int, title: str, pids: Sequence[int]) -> list[str]:
    out = ["*SET_PART_LIST", f"$# {title}", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
           _row((sid, 0.0, 0.0, 0.0, 0.0)), _hdr(tuple(f"pid{i}" for i in range(1, 9)))]
    for i in range(0, len(pids), 8):
        out.append(_row(tuple(int(p) for p in pids[i:i + 8])))
    return out


# ---------------------------------------------------------------- 센서 단면

def section_plane(rig: RigConfig, rig_parts: Sequence[RigPart]) -> tuple[float, ...]:
    """센서 단면 평면 9성분(xct..zct, xch..zch, xhev..zhev). 시험기 설정에 값이 없으면 센서 bbox 중심을 지나고
    법선 e_n(충격 반대 방향), 가장자리 방향 e_a인 평면."""
    force = rig.interface.force
    if force.section_plane:
        return tuple(float(v) for v in force.section_plane)
    part = next((p for p in rig_parts if p.pid == force.entity_id), None)
    if part is None or part.bbox is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"하중을 재는 파트 {force.entity_id}번의 위치를 알 수 없습니다 — "
                                                   "시험기 모델에 그 파트의 요소가 있는지 확인하거나 단면 위치를 직접 넣으세요")
    lo, hi = np.asarray(part.bbox.lo, dtype=float), np.asarray(part.bbox.hi, dtype=float)
    c = 0.5 * (lo + hi)
    e_n, e_a, _ = (np.asarray(v, dtype=float) for v in frame(rig.interface.impact_axis))
    return tuple(float(v) + 0.0 for v in (*c, *(c + e_n), *(c + e_a)))


def section_sign(rig: RigConfig, rig_parts: Sequence[RigPart]) -> float:
    """secforc 성분 → 하중 채널 부호. 단면 힘은 인장 양(+)으로 보고(실파일 미검증), 압축 하중이 양(+)이 되게
    법선의 해당 성분 부호를 뒤집는다: 부호 = force.sign × (−sign(n_c))."""
    force = rig.interface.force
    p = section_plane(rig, rig_parts)
    n = np.asarray(p[3:6]) - np.asarray(p[0:3])
    nc = float(n["xyz".index(force.component)])
    if abs(nc) <= 1e-12 * max(1.0, float(np.linalg.norm(n))):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"단면 법선에 힘 성분 {force.component}가 없다")
    return float(force.sign) * (-1.0 if nc > 0 else 1.0)


def _sensor_section(rig: RigConfig, rig_parts: Sequence[RigPart], sid: int) -> list[str]:
    """센서 파트 하나만 담은 파트 세트 + 단면 평면(하중 채널이 section일 때만). sid = 그 파트 세트 ID."""
    force = rig.interface.force
    if force.contact != "section":
        return []
    if force.entity_id not in {p.pid for p in rig_parts}:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"하중을 재는 파트 {force.entity_id}번이 시험기의 고정 파트에 없습니다 — "
                                                   "시험기 연결 설정의 하중 파트 번호를 확인하세요")
    p = section_plane(rig, rig_parts)
    L = _part_list(sid, "sensor_section", [int(force.entity_id)])
    L += ["*DATABASE_CROSS_SECTION_PLANE_ID", "$#    csid  title", _f(SECTION_CSID) + "matfit_sensor_section",
          _hdr(("psid", "xct", "yct", "zct", "xch", "ych", "zch")), _row((sid, *p[0:6])),
          _hdr(("xhev", "yhev", "zhev", "lenl", "lenm", "id", "itype")), _row((*p[6:9], 0.0, 0.0, 0, 0))]
    return L


# ---------------------------------------------------------------- 충격체와 case.k

def tip_elastic(imp: ImpactorSpec) -> tuple[float, float, bool] | None:
    """팁 재질 → 변형체 (E MPa, ν, hourglass). rigid면 None. 규칙은 stage7 `impactor_elastic`과 같다."""
    if imp.material == "rigid":
        return None
    preset = IMPACTOR_PRESETS.get(imp.material)
    e = imp.e_mpa if imp.e_mpa is not None else (preset[0] if preset else None)
    nu = imp.nu if imp.nu is not None else (preset[1] if preset else None)
    if e is None or nu is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"팁 재질 {imp.material}의 E·ν가 없다")
    hg = imp.hourglass if imp.hourglass is not None else imp.material == "urethane"
    return float(e), float(nu), bool(hg)


def _sampling_dt(request: OutputRequest) -> float:
    for ch in request.channels:
        if ch.name == "contact_force":
            return ch.sampling_dt_s
    if request.channels:
        return request.channels[0].sampling_dt_s
    raise MatfitError(ErrorCode.INVALID_INPUT, "출력 채널 요청이 없다")


def tip_density(case: SimulationCase, tip_pid: int) -> float:
    """팁 ro = 충격체 질량 / 팁 메쉬 체적(t/mm^3)."""
    mass = case.setup.load.impactor_mass_t
    if mass is None or mass <= 0:
        raise MatfitError(ErrorCode.INVALID_INPUT, "충격체 질량이 없다")
    vol = part_volume(case.mesh, tip_pid)
    if vol <= 0:
        raise MatfitError(ErrorCode.INVALID_INPUT, "팁 메쉬 체적이 0이다")
    return float(mass) / vol


def _velocity(rig: RigConfig, v0: float) -> tuple[float, float, float]:
    e_n = np.asarray(frame(rig.interface.impact_axis)[0], dtype=float)
    v = -float(v0) * e_n                                 # 충격 방향 = −e_n
    return tuple(float(c) + 0.0 for c in v)             # type: ignore[return-value]


def case_text(case: SimulationCase, rig: RigConfig, impactor: ImpactorSpec, request: OutputRequest,
              timestep_dt2ms: float | None = None, *, title: str, tip_pid: int, tip_mid: int,
              output_dt_s: float | None = None) -> str:
    """케이스 `case.k`: 종료 시간·출력·팁 재료(ro = m/V)·Hourglass·초기속도(v0 × 충격 방향).
    `timestep_dt2ms`가 있으면(시험기 .k에 `*CONTROL_TIMESTEP`이 없을 때만) 그 DT2MS로 카드를 더한다.
    `title` = 머리 주석의 이름, `output_dt_s` None = 출력 요청의 간격."""
    load = case.setup.load
    end = float(load.end_time_s)
    dt = float(output_dt_s) if output_dt_s is not None else _sampling_dt(request)
    ro = tip_density(case, tip_pid)
    elastic = tip_elastic(impactor)
    mid, pid = tip_mid, tip_pid
    vx, vy, vz = _velocity(rig, load.velocity_mm_s)
    L: list[str] = ["*KEYWORD", f"$ {title}: termination, output, tip material, initial velocity"]
    L += ["*CONTROL_TERMINATION", _hdr(("endtim", "endcyc", "dtmin", "endeng", "endmas")),
          _row((end, 0, 0.0, 0.0, 0.0))]
    if timestep_dt2ms is not None:
        L += [TIMESTEP_KEYWORD, _hdr(("dtinit", "tssfac", "isdo", "tslimt", "dt2ms")),
              _row((0.0, 0.0, 0, 0.0, timestep_dt2ms))]
    for kw in ("*DATABASE_RCFORC", "*DATABASE_NODOUT", "*DATABASE_GLSTAT"):
        L += [kw, _hdr(("dt", "binary", "lcur", "ioopt")), _row((dt, 1, 0, 1))]
    if rig.interface.force.contact == "section":     # binout에서 읽는다(binary 3 = ASCII + binout)
        L += ["*DATABASE_SECFORC", _hdr(("dt", "binary", "lcur", "ioopt")), _row((dt, 3, 0, 1))]
    if elastic is None:
        e, pr = STEEL[1], STEEL[2]
        con1 = _CON1[rig.interface.impact_axis[1]]
        L += ["*MAT_RIGID", "$# tip (ro = mass / tip volume)",
              _hdr(("mid", "ro", "e", "pr", "n", "couple", "m", "alias")),
              _row((mid, ro, e, pr, 0.0, 0.0, 0.0)),
              _hdr(("cmo", "con1", "con2")), _row((1.0, con1, 7.0)),
              _hdr(("lco_a1", "a2", "a3", "v1", "v2", "v3")), _row((0.0, 0.0, 0.0, 0.0, 0.0, 0.0))]
        L += ["*INITIAL_VELOCITY_RIGID_BODY", _hdr(("pid", "vx", "vy", "vz", "vxr", "vyr", "vzr")),
              _row((pid, vx, vy, vz, 0.0, 0.0, 0.0))]
    else:
        L += ["*MAT_ELASTIC", "$# tip (ro = mass / tip volume)",
              _hdr(("mid", "ro", "e", "pr", "da", "db", "k")),
              _row((mid, ro, elastic[0], elastic[1], 0.0, 0.0, 0.0))]
        if elastic[2]:
            L += ["*HOURGLASS", _hdr(("hgid", "ihq", "qm", "ibq", "q1", "q2", "qb", "qw")),
                  _row((mid, HOURGLASS[0], HOURGLASS[1], 0, 1.5, 0.06, 0.1, 0.1))]
        L += ["*INITIAL_VELOCITY_GENERATION", _hdr(("id", "styp", "omega", "vx", "vy", "vz", "ivatn", "icid")),
              _row((pid, 2, 0.0, vx, vy, vz, 0, 0)),
              _hdr(("xc", "yc", "zc", "nx", "ny", "nz", "phase", "irigid")),
              _row((0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0))]
    L.append("*END")
    _check_lines(L, "case.k")
    return "\n".join(L) + "\n"


def output_mapping(rig: RigConfig, rig_parts: Sequence[RigPart], impactor: ImpactorSpec, *, tip_pid: int,
                   tip_node: int, tip_cid: int) -> OutputMapping:
    """contact_force = rcforc(rig 센서 cid 또는 팁 접촉 tip_cid) 또는 secforc(센서 단면),
    impactor_displacement = nodout tip_node(강체 팁이면 rigid_pid = 팁 PID)."""
    iface = rig.interface
    force = iface.force
    if force.contact == "section":
        fch = ChannelMap("contact_force", "secforc", SECTION_CSID, force.component, section_sign(rig, rig_parts))
    else:
        cid = int(force.entity_id) if force.contact == "rig" else tip_cid
        fch = ChannelMap("contact_force", "rcforc", cid, force.component, float(force.sign))
    axis = iface.impact_axis
    sign = -1.0 if axis.startswith("-") else 1.0
    rigid = tip_pid if tip_elastic(impactor) is None else 0   # 강체 팁: 팁 절점 변위 = 강체 변위(GPU rbdout)
    return OutputMapping(
        (fch,
         ChannelMap("impactor_displacement", "nodout", tip_node, axis[1], sign, rigid_pid=rigid)),
        (("force_time", "time", "contact_force"),
         ("force_displacement", "impactor_displacement", "contact_force")))


# ---------------------------------------------------------------- 잡 폴더에 쓰기

def _artifact(files: LocalProjectFiles, rel: str, data: bytes, kind: str) -> ArtifactRef:
    """같은 바이트가 이미 있으면 다시 쓰지 않는다."""
    if files.exists(rel) and files.read_bytes(rel) == data:
        sha = sha256_bytes(data)
        return ArtifactRef(f"{kind}-{sha[:12]}", rel, kind, 1, sha)
    return files.write_bytes_atomic(rel, data, kind=kind)


def _shared(files: LocalProjectFiles, target: WorkspaceRef, shared: str | None, name: str, data: bytes,
            kind: str, check_existing: bool) -> tuple[ArtifactRef, str]:
    """잡 폴더면 실행 공유 경로(shared)에 두고 상대 include 경로를, 아니면 대상 폴더에 둔다."""
    if shared is None:
        return _artifact(files, f"{target.path}/{name}", data, kind), name
    if check_existing and files.exists(shared):
        old = files.read_bytes(shared)
        if sha256_bytes(old) != sha256_bytes(data):
            raise MatfitError(ErrorCode.HASH_MISMATCH, f"실행 공유 사본이 확정 당시와 다르다: {shared}")
        ref = ArtifactRef(f"{kind}-{sha256_bytes(data)[:12]}", shared, kind, 1, sha256_bytes(data))
    else:
        ref = _artifact(files, shared, data, kind)
    rel = posixpath.relpath(shared, target.path)
    if len(rel) > 78:     # include 경로가 길면 잡 폴더에 복사
        return _artifact(files, f"{target.path}/{name}", data, kind), name
    return ref, rel


# ---------------------------------------------------------------- 케이스 Time step

TIMESTEP_KEYWORD = "*CONTROL_TIMESTEP"
_DT2MS_FIELD = 4                       # *CONTROL_TIMESTEP 첫 카드 5번째 칸(DTINIT TSSFAC ISDO TSLIMT DT2MS …)
_LONG_RE = re.compile(rb"LONG\s*=\s*Y", re.IGNORECASE)


def rig_with_dt2ms(data: bytes, dt2ms: float) -> tuple[bytes, int]:
    """rig_fixed.k의 모든 `*CONTROL_TIMESTEP` 첫 카드에서 DT2MS 칸만 `dt2ms`로 바꾼다(나머지 바이트·줄바꿈 그대로).
    고정 폭(10자, 키워드 뒤 `+`나 `*KEYWORD LONG=Y`면 20자, `-`면 10자)과 쉼표 자유 형식을 읽는다. 첫 카드가 없으면(다음 줄이
    키워드·파일 끝) DT2MS만 넣은 카드를 끼운다. 반환 = (새 바이트, 바꾼 카드 수). 0이면 원본 그대로다."""
    lines = data.splitlines(keepends=True)
    eol = b"\r\n" if b"\r\n" in data else b"\n"
    long_all = False
    pending: int | None = None             # 첫 카드를 기다리는 *CONTROL_TIMESTEP의 칸 폭
    out: list[bytes] = []
    n = 0

    def card(width: int) -> bytes:
        return "".join(format_field(v, width) for v in (0.0, 0.0, 0, 0.0, dt2ms)).encode("ascii") + eol

    for line in lines:
        body = line.rstrip(b"\r\n")
        head = body.lstrip()
        if head.startswith(b"*"):
            if pending is not None:        # 카드 없이 다음 키워드: 기본값 + DT2MS 카드를 끼운다
                out.append(card(pending))
                n += 1
                pending = None
            tokens = head.split()
            kw = tokens[0].upper() if tokens else b""
            mark = kw[-1:] if kw[-1:] in (b"+", b"-") else (tokens[1] if len(tokens) > 1 and tokens[1] in (b"+", b"-")
                                                            else b"")
            if kw == b"*KEYWORD" and _LONG_RE.search(head):
                long_all = True
            if kw.rstrip(b"+-") == TIMESTEP_KEYWORD.encode("ascii"):
                pending = 20 if mark == b"+" or (long_all and mark != b"-") else 10
            out.append(line)
            continue
        if pending is None or head.startswith(b"$"):
            out.append(line)
            continue
        new = _set_field(body, _DT2MS_FIELD, pending, dt2ms)
        out.append(new + line[len(body):])
        n += 1
        pending = None
    if pending is not None:
        if out and not out[-1].endswith((b"\n", b"\r")):
            out.append(eol)
        out.append(card(pending))
        n += 1
    return (b"".join(out), n) if n else (data, 0)


def _set_field(body: bytes, index: int, width: int, value: float) -> bytes:
    """카드 한 줄의 `index`번째 칸을 `value`로(쉼표가 있으면 자유 형식, 없으면 고정 폭)."""
    if b"," in body:
        parts = body.split(b",")
        parts += [b""] * (index + 1 - len(parts))
        parts[index] = format_field(value, width).strip().encode("ascii")
        return b",".join(parts)
    padded = body.ljust(width * (index + 1))
    return padded[:width * index] + format_field(value, width).encode("ascii") + padded[width * (index + 1):]
