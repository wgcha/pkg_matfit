"""LS-DYNA 덱 빌더: `model.k`(메쉬·지그·접촉·하중·출력) + `material.k`(공용 인코더) + `main.k`."""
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
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.domain.materials import static_field_hash
from ap_pkg_matfit.domain.mesh import MeshResult
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.domain.tests import OutputRequest

from ...files.project_files import LocalProjectFiles
from .material_cards import format_field

MAIN_FILE = "main.k"
MODEL_FILE = "model.k"
MATERIAL_FILE = "material.k"
META_FILE = "deck_meta.json"
JIG_MID_BASE = 1001
STEEL = (7.85e-9, 2.1e5, 0.3)      # RO t/mm^3, E MPa, PR
_RUN_JOB_RE = re.compile(r"^(runs/[^/]+)/jobs/")
# plastic_erosion@1 파라미터 단위 — 덱 정적 필드 지문 재계산용 (Mock과 같은 규칙, 상호 import 금지)
_PARAM_UNITS = {
    "rho": U.DENSITY, "nu": U.DIMENSIONLESS, "static_e": U.STRESS, "sigma_y": U.STRESS, "etan": U.STRESS,
    "dynamic_e": U.STRESS, "tens_stress": U.STRESS, "tens_strain": U.DIMENSIONLESS,
    "comp_pressure": U.STRESS, "comp_strain": U.DIMENSIONLESS,
}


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
        return OutputMapping(
            (ChannelMap("contact_force", "rcforc", lay.contact_id[imp], "z", -1.0),
             ChannelMap("impactor_displacement", "rbdout", lay.jig_pid[imp], "z", -1.0)),
            (("force_time", "time", "contact_force"),
             ("force_displacement", "impactor_displacement", "contact_force")))
    forces = tuple(ChannelMap("punch_force", "rcforc", lay.contact_id[p], "z", -1.0) for p in lay.punches)
    disp = ChannelMap("punch_displacement", "rbdout", lay.jig_pid[lay.punches[0]], "z", -1.0)
    return OutputMapping(forces + (disp,), (("force_displacement", "punch_displacement", "punch_force"),))


def _check_ids(mesh: MeshResult) -> None:
    for name, arr, width in (("node", mesh.node_ids, 8), ("element", mesh.element_ids, 8),
                             ("part", mesh.element_part_ids, 8)):
        if arr.size and (int(arr.min()) < 1 or len(str(int(arr.max()))) > width):
            raise MatfitError(ErrorCode.CARD_INVALID, f"{name} ID가 {width}자 필드에 들어가지 않는다")


def _model_text(case: SimulationCase, request: OutputRequest) -> str:
    """`model.k` 본문(골든 고정 키워드 순서). 재료 MID는 `card_context.mid_map`."""
    mesh, setup, geo = case.mesh, case.setup, case.geometry
    lay = _Layout(case)
    mids = dict(case.card_context.mid_map)
    missing = sorted({p.material for p in lay.layer_parts if p.material not in mids})
    if missing:
        raise MatfitError(ErrorCode.CARD_INVALID, f"층 재료 MID 매핑 없음: {missing}")
    _check_ids(mesh)
    dt = _sampling_dt(request)
    end = setup.load.end_time_s
    v = setup.load.velocity_mm_s
    L: list[str] = ["*KEYWORD", "*TITLE",
                    f"matfit model {setup.test_id} {setup.jig.profile_id} {setup.orientation}"]
    L += ["*CONTROL_TERMINATION", _hdr(("endtim", "endcyc", "dtmin", "endeng", "endmas")),
          _row((end, 0, 0.0, 0.0, 0.0))]
    L += ["*CONTROL_TIMESTEP", _hdr(("dtinit", "tssfac", "isdo", "tslimt", "dt2ms", "lctm", "erode", "ms1st")),
          _row((0.0, 0.9, 0, 0.0, 0.0, 0, 0, 0))]
    for kw in ("*DATABASE_RCFORC", "*DATABASE_RBDOUT"):
        L += [kw, _hdr(("dt", "binary", "lcur", "ioopt")), _row((dt, 1, 0, 1))]
    # 절점: i8, 3×16, i8, i8
    L += ["*NODE", "$#" + "nid".rjust(6) + "".join(n.rjust(16) for n in ("x", "y", "z")) + "tc".rjust(8)
          + "rc".rjust(8)]
    for nid, (x, y, z) in zip(mesh.node_ids.tolist(), mesh.nodes.tolist()):
        L.append(_f(int(nid), 8) + _f(x, 16) + _f(y, 16) + _f(z, 16) + _f(0, 8) + _f(0, 8))
    # 요소: eid pid n1..n8 (10×8 한 줄)
    L += ["*ELEMENT_SOLID", _hdr(("eid", "pid", "n1", "n2", "n3", "n4", "n5", "n6", "n7", "n8"), 8)]
    for eid, pid, conn in zip(mesh.element_ids.tolist(), mesh.element_part_ids.tolist(), mesh.elements.tolist()):
        L.append(_row((int(eid), int(pid), *(int(n) for n in conn)), 8))
    L += ["*SECTION_SOLID", _hdr(("secid", "elform", "aet")), _row((1, 1, 0)), _row((2, 1, 0))]
    part_hdr = _hdr(("pid", "secid", "mid", "eosid", "hgid", "grav", "adpopt", "tmid"))
    L.append("*PART")
    for p in lay.layer_parts:
        L += ["$# title", p.name, part_hdr, _row((p.part_id, 1, mids[p.material], 0, 0, 0, 0, 0))]
    for j in lay.jigs:
        L += ["$# title", j.name, part_hdr, _row((lay.jig_pid[j.name], 2, lay.jig_mid[j.name], 0, 0, 0, 0, 0))]
    # 강체 지그
    node_index = {int(n): i for i, n in enumerate(mesh.node_ids.tolist())}
    L.append("*MAT_RIGID")
    for j in lay.jigs:
        ro, e, pr = STEEL
        if j.name == "impactor":
            mass = setup.load.impactor_mass_t
            if mass is None or mass <= 0:
                raise MatfitError(ErrorCode.INVALID_INPUT, "충격 임팩터 질량이 없다")
            sel = mesh.element_part_ids == lay.jig_pid[j.name]
            idx = np.vectorize(node_index.__getitem__)(mesh.elements[sel])
            ro = float(mass) / float(_hexa_volumes(np.asarray(mesh.nodes), idx).sum())
        con1 = 7.0 if j.role == "support" else 4.0
        L += [f"$# {j.name}", _hdr(("mid", "ro", "e", "pr", "n", "couple", "m", "alias")),
              _row((lay.jig_mid[j.name], ro, e, pr, 0.0, 0.0, 0.0)),
              _hdr(("cmo", "con1", "con2")), _row((1.0, con1, 7.0)),
              _hdr(("lco_a1", "a2", "a3", "v1", "v2", "v3")), _row((0.0, 0.0, 0.0, 0.0, 0.0, 0.0))]
    # 세그먼트 세트(메쉬 ID·이름 그대로)
    for s in mesh.segment_sets:
        L += ["*SET_SEGMENT", f"$# {s.name}", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
              _row((s.set_id, 0.0, 0.0, 0.0, 0.0)), _hdr(("n1", "n2", "n3", "n4"))]
        L += [_row(tuple(int(n) for n in seg)) for seg in np.asarray(s.segments).tolist()]
    # 접촉: 지그마다 (순번 = rcforc 접촉 ID)
    for j in lay.jigs:
        slave = lay.sets.get(f"{j.name}_surface")
        master = lay.sets.get("specimen_bottom" if j.role == "support" else "specimen_top")
        if slave is None or master is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"접촉 세트 없음: {j.name}")
        L += ["*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE", f"$# contact {lay.contact_id[j.name]}: {j.name}",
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
        L += ["*BOUNDARY_PRESCRIBED_MOTION_RIGID", _hdr(("pid", "dof", "vad", "lcid", "sf"))]
        L += [_row((lay.jig_pid[p], 3, 0, 1, -v)) for p in lay.punches]
    else:
        L += ["*INITIAL_VELOCITY_RIGID_BODY", _hdr(("pid", "vx", "vy", "vz", "vxr", "vyr", "vzr"))]
        L += [_row((lay.jig_pid[p], 0.0, 0.0, -v, 0.0, 0.0, 0.0)) for p in lay.punches]
    L.append("*END")
    for ln in L:
        if len(ln) > 80 or "\t" in ln:
            raise MatfitError(ErrorCode.CARD_INVALID, f"덱 줄 형식 오류(80자·탭): {ln[:40]!r}…")
    return "\n".join(L) + "\n"


def _model_key(case: SimulationCase) -> str:
    """model.k 공유 키: 셋업(케이스 ID 제외)·형상·메쉬 지문·MID 매핑."""
    return content_hash({"setup": dataclasses.replace(case.setup, case_id=""), "geometry": case.geometry,
                         "mesh": _cached_mesh_fingerprint(case.mesh), "mid_map": case.card_context.mid_map,
                         "unit_system": case.card_context.unit_system})


def _main_text(model_rel: str) -> str:
    return f"*KEYWORD\n*INCLUDE\n{model_rel}\n*INCLUDE\n{MATERIAL_FILE}\n*END\n"


class LsDynaDeckBuilder:  # DeckBuilder
    def __init__(self, files: LocalProjectFiles, encoder: MaterialEncoder) -> None:
        self._files = files
        self._encoder = encoder

    def _check_lock(self, case: SimulationCase) -> None:
        if case.lock_static_hash is None:
            return
        units = {k: _PARAM_UNITS[k.partition(".")[2]] for k in case.locked_keys
                 if k.partition(".")[2] in _PARAM_UNITS}
        sh = static_field_hash(case.material.parameters, case.locked_keys, case.material.model_id,
                               case.material.schema_version, units)
        if sh != case.lock_static_hash:
            raise MatfitError(ErrorCode.LOCK_MISMATCH, "덱 정적 필드 지문이 Lock과 다르다")

    def build(self, case: SimulationCase, request: OutputRequest, target: WorkspaceRef) -> DeckRef:
        if case.card_context.unit_system != U.REQUIRED_UNIT_SYSTEM:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"단위계는 {U.REQUIRED_UNIT_SYSTEM}만 허용: {case.card_context.unit_system}")
        if not case.mesh.ok:
            raise MatfitError(ErrorCode.INVALID_INPUT, "메쉬 검사 실패 모델로 덱을 만들 수 없다")
        self._check_lock(case)
        bundle = self._encoder.encode(case.material, case.card_context)   # MID 범위·단위 검사 포함
        text = _model_text(case, request).encode("utf-8")
        key = _model_key(case)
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
        main = self._files.write_bytes_atomic(f"{target.path}/{MAIN_FILE}", _main_text(rel).encode("utf-8"),
                                              kind="lsdyna_main")
        self._files.write_json_atomic(f"{target.path}/{META_FILE}", {
            "end_time_s": case.setup.load.end_time_s, "model": rel, "model_sha256": model_ref.sha256,
            "material_sha256": mat.sha256, "encoder_version": bundle.encoder_version,
            "test_id": case.setup.test_id}, kind="lsdyna_deck_meta")
        fp = content_hash({"main": main.sha256, "model": model_ref.sha256, "material": mat.sha256})
        return DeckRef(main, (model_ref, mat), _output_mapping(case), fp)
