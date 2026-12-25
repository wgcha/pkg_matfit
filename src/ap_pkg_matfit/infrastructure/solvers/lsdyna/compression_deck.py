"""압축 시편(원기둥·직육면체·원뿔대)의 LS-DYNA 덱(계약 stage29-compression §6.2): 형상·평판·접촉을 담은 `model.k` 글,
제어·출력·하중을 담은 `main.k` 글, 그리고 `deck.py`가 부르는 `build`.

- 위아래 강체 평판 두 장이 시편을 누른다. 아래 평판은 고정, 위 평판은 z로만 움직인다. 하중 계획 종류(`CompressionLoad.kind`,
  = `LoadSpec.kind`)가 위 평판 카드를 고른다: 처방 속도(준정적)면 −v로 계속 내려오고(`*BOUNDARY_PRESCRIBED_MOTION_RIGID`),
  처음 속도(충격, §16.5)면 처방 운동 없이 `*INITIAL_VELOCITY_RIGID_BODY` vz = −v₀로 닿은 채 시작해 느려지다 되튄다.
- 하중 = 아래 평판 접촉(2)의 시편 쪽 z 반력 × +1(로드셀·하중계), 변위 = 위 평판 절점 하나의 nodout z × −1(`rigid_pid` = 위
  평판: nodout이 없는 GPU 판독기는 rbdout으로 읽는다). rbdout은 ASCII로만 읽히므로 binout만 쓰는 MPP 실행을 위해 테이프 ENF
  덱과 같이 nodout으로 읽는다. 채널 이름은 준정적 `punch_force`·`punch_displacement`(F–δ), 충격 `contact_force`·
  `impactor_displacement`(F–t와 되튐 전까지의 F–δ, CHIT와 같은 이름).
- 위 평판 밀도 = 케이스 하중 `mass` / 위 평판 부피(D15). 질량이 없으면 강 밀도(충격은 질량이 필수라 늘 질량에서).
- `model.k`는 두 방식이 같은 글이다(같은 시편·마찰·질량이면 실행 폴더에서 나눠 쓴다).
- 시편 재료 카드는 `MaterialEncoder` 출력(`material.k`)을 `*INCLUDE` 한다. 재료 법칙이 서지 않는 값(접선계수 ≥ 탄성계수)은
  Mock과 같이 파일을 쓰기 전에 계산 실패(NUMERICAL_FAILURE)로 돌려준다.
- 가져온 상세 모델(C4, 계약 §8): 절점·요소·`*PART`는 메쉬에서 새로 쓰고(원본 절점·요소 = 순번 + 1, 파트 =
  `IMPORTED_PART_BASE` + 순번), 원본의 단면·hourglass·keep 재료·세트·안쪽 접촉은 `package_writer.imported_cards`로 ID만 바꿔
  옮긴다(CHIT 가져온 모델과 같은 함수, ID 기저 `IMPORTED_IDS`). 연결(link) 파트의 재료는 `material.k`의 MID다. 평판·평판 접촉·
  위 평판 카드는 압축 시편과 같고, 평판 접촉의 상대 면은 원본 바깥 면 전체다. 원본은 `inputs/packages/<PKG>/<sha12>/package.k`.

실제 LS-DYNA로 돌려 보지 않았다(계약 §14.2). 특히 아래 평판 접촉 반력 부호(+1)는 가정이다 — 반대면 `FORCE_SIGN`만 고친다.
"""
from __future__ import annotations

import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ap_pkg_matfit.application.ports import ChannelMap, DeckRef, OutputMapping, SimulationCase
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.chit_spec import IdPlan
from ap_pkg_matfit.domain.compression_case import (
    INITIAL, TSSFAC, CompressionLoad, check_laws, load_of, platen_density,
)
from ap_pkg_matfit.domain.compression_mesh import IMPORTED_PART_BASE, PART_IDS, PLATEN_NAMES
from ap_pkg_matfit.domain.compression_spec import CompressionAssembly, ImportedModel
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes, to_jsonable
from ap_pkg_matfit.domain.mesh import MeshResult
from ap_pkg_matfit.domain.package_import import ImportedPackage, PartLink, package_source_rel
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.domain.tests import OutputRequest

from .chit_deck import STEEL, _check_ids, _check_lines, _contact, _f, _hdr, _row
from .raw_cards import check_curve_ids

MAIN_FILE = "main.k"                    # deck.py와 같은 파일 이름(그 모듈을 import하면 순환이 된다)
MODEL_FILE = "model.k"
MATERIAL_FILE = "material.k"
META_FILE = "deck_meta.json"
_RUN_JOB_RE = re.compile(r"^(runs/[^/]+)/jobs/")

SECID_SPECIMEN, SECID_PLATEN = 1, 2     # 굽힘 덱과 같은 단면(둘 다 elform 1, 모래시계 카드 없음)
MID_PLATEN = {"platen_bottom": 1001, "platen_top": 1002}     # 시편 재료 MID는 1 ~ 999
CON_PLATEN = {"platen_bottom": (7.0, 7.0), "platen_top": (4.0, 7.0)}   # 아래 = 고정, 위 = z 이동만
CONTACT_IDS = {"platen_top": 1, "platen_bottom": 2}          # rcforc 접촉 ID(순서 고정)
FORCE_CONTACT = CONTACT_IDS["platen_bottom"]
FORCE_SIGN = 1.0                        # 아래 평판이 시편을 +z로 민다(가정, §14.2)
DISP_SIGN = -1.0                        # 위 평판은 −z로 내려온다(굽힘 압자와 같은 규칙)
LCID_VELOCITY = 1
HISTORY_ROWS = 1000                     # 하중·변위·에너지 기록 수
D3PLOT_STATES = 20
BINARY = 3                              # 출력 형식: ASCII와 binout 둘 다(MPP는 binout만 쓴다)
# 가져온 모델 원본 카드의 ID 기저(`package_writer.imported_cards`): 절점·요소 1부터(메쉬 순번 + 1), 파트 101부터, 단면 101부터,
# keep 재료 1200부터·hourglass 1300부터(link 재료 MID 1~10, 평판 1001·1002와 겹치지 않게), 세트 300부터, 안쪽 접촉 14부터
IMPORTED_IDS = IdPlan(node=1, element=1, part=IMPORTED_PART_BASE, mid=1000, secid=100, set=100, contact=10)


@dataclass(frozen=True, eq=False, slots=True)
class CompressionDeckInput:
    assembly: CompressionAssembly
    mesh: MeshResult
    mid_map: tuple[tuple[str, int], ...]             # 재료 이름 → MID(시편)
    load: CompressionLoad


def _check(inp: CompressionDeckInput) -> None:
    if not inp.mesh.ok:
        failed = ", ".join(c.name for c in inp.mesh.checks if not c.passed)
        raise MatfitError(ErrorCode.INVALID_INPUT, f"메쉬 검사를 통과하지 못한 압축 모델로는 덱을 만들 수 없습니다: {failed}")
    model = inp.assembly.imported
    if model is not None:
        missing = sorted({p.material for p in model.parts if p.material and p.material not in dict(inp.mid_map)})
        if missing:
            raise MatfitError(ErrorCode.CARD_INVALID, f"가져온 모델의 연결 재료 MID 매핑 없음: {missing}")
        return
    if inp.assembly.specimen is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "압축 시편 정보가 없습니다")
    if inp.assembly.specimen.material not in dict(inp.mid_map):
        raise MatfitError(ErrorCode.CARD_INVALID, f"시편 재료 MID 매핑 없음: {inp.assembly.specimen.material!r}")


def shape_name(asm: CompressionAssembly) -> str:
    """제목·메타에 적는 시편 이름: 모양(cylinder·box·frustum) 또는 가져온 모델 "imported"."""
    if asm.imported is not None:
        return "imported"
    return asm.specimen.shape if asm.specimen is not None else ""


def top_density(inp: CompressionDeckInput) -> float:
    """위 평판 *MAT_RIGID 밀도 t/mm³(질량이 없으면 강 밀도)."""
    return platen_density(inp.assembly, inp.load.mass_t, STEEL[0])


def track_node(inp: CompressionDeckInput) -> int:
    """변위를 기록할 절점: 위 평판(강체)의 가장 작은 절점 ID. 강체라 어느 절점이든 z 이동이 같다."""
    mesh = inp.mesh
    used = np.unique(mesh.elements[mesh.element_part_ids == PART_IDS["platen_top"]])
    ids = mesh.node_ids[np.isin(mesh.node_ids, used)]
    if ids.size == 0:
        raise MatfitError(ErrorCode.CARD_INVALID, "위 평판 절점이 없어 변위를 기록할 수 없습니다")
    return int(ids.min())


def _mesh_lines(mesh: MeshResult) -> list[str]:
    out = ["*NODE", "$#" + "nid".rjust(6) + "".join(n.rjust(16) for n in ("x", "y", "z")) + "tc".rjust(8) + "rc".rjust(8)]
    out += [_f(n, 8) + _f(x, 16) + _f(y, 16) + _f(z, 16) + _f(0, 8) + _f(0, 8)
            for n, (x, y, z) in zip(mesh.node_ids.tolist(), mesh.nodes.tolist())]
    out += ["*ELEMENT_SOLID", _hdr(("eid", "pid", "n1", "n2", "n3", "n4", "n5", "n6", "n7", "n8"), 8)]
    out += [_row((eid, pid, *conn), 8) for eid, pid, conn in zip(
        mesh.element_ids.tolist(), mesh.element_part_ids.tolist(), mesh.elements.tolist())]
    return out


_PART_HDR = _hdr(("pid", "secid", "mid", "eosid", "hgid", "grav", "adpopt", "tmid"))


def _part_lines(inp: CompressionDeckInput) -> list[str]:
    """단면·파트와 두 평판의 *MAT_RIGID. 시편 MID는 인코더 매핑."""
    mids = dict(inp.mid_map)
    spec = inp.assembly.specimen
    assert spec is not None
    part_hdr = _PART_HDR
    out = ["*SECTION_SOLID", _hdr(("secid", "elform", "aet")), _row((SECID_SPECIMEN, 1, 0)), _row((SECID_PLATEN, 1, 0)),
           "*PART"]
    for name, pid in PART_IDS.items():
        secid, mid = (SECID_SPECIMEN, mids[spec.material]) if name == "specimen" else (SECID_PLATEN, MID_PLATEN[name])
        out += ["$# title", name, part_hdr, _row((pid, secid, mid, 0, 0, 0, 0, 0))]
    return out + _rigid_lines(inp)


def _rigid_lines(inp: CompressionDeckInput) -> list[str]:
    """두 평판의 *MAT_RIGID(아래 = 고정, 위 = z 이동만, 위 평판 밀도 = 질량 / 부피)."""
    out: list[str] = []
    _, e, pr = STEEL
    for name, mid in MID_PLATEN.items():
        ro = top_density(inp) if name == "platen_top" else STEEL[0]
        con1, con2 = CON_PLATEN[name]
        out += ["*MAT_RIGID", f"$# {name}", _hdr(("mid", "ro", "e", "pr", "n", "couple", "m", "alias")),
                _row((mid, ro, e, pr, 0.0, 0.0, 0.0)), _hdr(("cmo", "con1", "con2")), _row((1.0, con1, con2)),
                _hdr(("lco_a1", "a2", "a3", "v1", "v2", "v3")), _row((0.0, 0.0, 0.0, 0.0, 0.0, 0.0))]
    return out


def _contact_lines(inp: CompressionDeckInput) -> list[str]:
    """세그먼트 세트 셋과 접촉 둘: 1 = 위 평판 면(슬레이브) ↔ 시편 바깥 면(마스터), 2 = 아래 평판 면 ↔ 시편."""
    jig = inp.assembly.jig
    friction = (float(jig.friction_static), None if jig.friction_dynamic is None else float(jig.friction_dynamic),
                float(jig.friction_decay))
    sets = {s.name: s for s in inp.mesh.segment_sets}
    out: list[str] = []
    for s in inp.mesh.segment_sets:
        out += ["*SET_SEGMENT", f"$# {s.name}", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
                _row((s.set_id, 0.0, 0.0, 0.0, 0.0)), _hdr(("n1", "n2", "n3", "n4"))]
        out += [_row(seg) for seg in np.asarray(s.segments).tolist()]
    for name, cid in CONTACT_IDS.items():
        out += _contact("*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID", cid, name, sets[f"{name}_face"].set_id,
                        sets["specimen_skin"].set_id, 0, 0, *friction)
    return out


def model_text(inp: CompressionDeckInput, source: bytes | None = None) -> str:
    """형상·파트·평판 재료·세트·접촉. 위 평판 운동·제어·출력은 `main.k`에 있어 같은 형상·질량끼리(준정적·충격 사이에도) 나눠
    쓸 수 있다. 가져온 모델은 원본 바이트(`source`)가 있어야 한다(`_imported_model_text`)."""
    _check(inp)
    _check_ids(inp.mesh)
    if inp.assembly.imported is not None:
        if source is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 모델의 압축 model.k에는 원본 .k가 필요합니다")
        return _imported_model_text(inp, inp.assembly.imported, source)
    spec = inp.assembly.specimen
    assert spec is not None
    out = ["*KEYWORD", f"$ matfit compression {spec.shape} model (platens: bottom fixed, top moves -z)",
           *_mesh_lines(inp.mesh), *_part_lines(inp), *_contact_lines(inp), "*END"]
    _check_lines(out, "model.k")
    return "\n".join(out) + "\n"


def imported_package(model: ImportedModel) -> ImportedPackage:
    """원본 카드 재번호(`imported_cards`)가 쓰는 연결 정보만 담은 가져온 패키지(파트별 link·keep, 원본 이름·sha)."""
    links = tuple(PartLink(p.pid, "link", p.material) if p.material else PartLink(p.pid, "keep", "")
                  for p in sorted(model.parts, key=lambda q: q.pid))
    return ImportedPackage(model.source_name, model.source_sha256, (), links, mount=model.mount)  # type: ignore[arg-type]


def _imported_model_text(inp: CompressionDeckInput, model: ImportedModel, source: bytes) -> str:
    """가져온 모델 `model.k`: 생성 줄(절점·요소·평판 단면·파트·평판 재료·세트·평판 접촉, 80자 검사) 다음에 원본에서 옮긴 카드
    (원본 형식 그대로). 원본 파트 재번호가 메쉬 파트와 다르면 INVALID_INPUT."""
    from .package_writer import imported_cards      # 늦은 import: 원본 판독기는 가져온 모델에서만 쓴다

    if sha256_bytes(source) != model.source_sha256:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"가져온 모델 {model.package_id}의 원본이 PKG에 적힌 것과 다릅니다")
    cards = imported_cards(source, model.source_name, IMPORTED_IDS, imported_package(model))
    mesh, mids = inp.mesh, dict(inp.mid_map)
    names = {p.part_id: p.name for p in mesh.parts}
    own = sorted(p.part_id for p in mesh.parts if p.role == "layer")
    orig_of = {new: old for old, new in cards.pid_map.items()}
    if sorted(orig_of) != own:
        raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 모델 파트 재번호가 메쉬 파트와 다릅니다")
    by_pid = {p.pid: p for p in model.parts}
    out = ["*KEYWORD", "$ matfit compression imported model (platens: bottom fixed, top moves -z)",
           f"$ imported package {model.package_id} sha256 {model.source_sha256[:12]} mount {model.mount}",
           *_mesh_lines(mesh),
           "*SECTION_SOLID", _hdr(("secid", "elform", "aet")), _row((SECID_PLATEN, 1, 0)), "*PART"]
    for pid in own:
        old = orig_of[pid]
        part = by_pid[old]
        mid = mids[part.material] if part.material else cards.keep_mid[part.mid]
        out += ["$# title", names[pid][:70], _PART_HDR,
                _row((pid, cards.part_secid[old], mid, 0, cards.part_hgid[old], 0, 0, 0))]
    for name in PLATEN_NAMES:
        out += ["$# title", name, _PART_HDR, _row((PART_IDS[name], SECID_PLATEN, MID_PLATEN[name], 0, 0, 0, 0, 0))]
    out += [*_rigid_lines(inp), *_contact_lines(inp)]
    _check_lines(out, "model.k")
    kept = ["$ ---- imported package cards (renumbered from source) ----",
            *cards.sections, *cards.hourglass, *cards.materials, *cards.sets, *cards.contacts]
    kept += [f"$ dropped {kind} {oid}: {why}"[:80] for kind, oid, why in cards.dropped]
    return "\n".join([*out, *kept, "*END"]) + "\n"


def _top_platen_lines(inp: CompressionDeckInput) -> list[str]:
    """위 평판을 움직이는 카드. 처방 속도: 속도 곡선 + 처방 운동(−v로 계속). 처음 속도: 처음 속도 카드 하나(vz = −v₀)."""
    end, v, pid = inp.load.end_time_s, inp.load.velocity_mm_s, PART_IDS["platen_top"]
    if inp.load.kind == INITIAL:
        return ["*INITIAL_VELOCITY_RIGID_BODY", _hdr(("pid", "vx", "vy", "vz", "vxr", "vyr", "vzr")),
                _row((pid, 0.0, 0.0, -v, 0.0, 0.0, 0.0))]
    return ["*DEFINE_CURVE", _hdr(("lcid", "sidr", "sfa", "sfo", "offa", "offo", "dattyp")),
            _row((LCID_VELOCITY, 0, 1.0, 1.0, 0.0, 0.0, 0)), "$#" + "a1".rjust(18) + "o1".rjust(20),
            _row((0.0, 1.0), 20), _row((end, 1.0), 20),
            "*BOUNDARY_PRESCRIBED_MOTION_RIGID", _hdr(("pid", "dof", "vad", "lcid", "sf")),
            _row((pid, 3, 0, LCID_VELOCITY, -v))]


def main_text(inp: CompressionDeckInput, includes: Sequence[str]) -> str:
    """제어·출력·위 평판 운동(처방 속도 또는 처음 속도)과 `*INCLUDE`(형상·재료 파일의 상대 경로)."""
    _check(inp)
    end = inp.load.end_time_s
    every, output = end / HISTORY_ROWS, _hdr(("dt", "binary", "lcur", "ioopt"))
    title = f"matfit compression {'impact ' if inp.load.kind == INITIAL else ''}{shape_name(inp.assembly)}"
    out = ["*KEYWORD", "*TITLE", title, f"$# units: {U.REQUIRED_UNIT_SYSTEM}",
           "*CONTROL_TERMINATION", _hdr(("endtim", "endcyc", "dtmin", "endeng", "endmas")), _row((end, 0, 0.0, 0.0, 0.0)),
           "*CONTROL_TIMESTEP", _hdr(("dtinit", "tssfac", "isdo", "tslimt", "dt2ms", "lctm", "erode", "ms1st")),
           _row((0.0, TSSFAC, 0, 0.0, float(inp.load.dt2ms_s or 0.0), 0, 0, 0)),
           "*CONTROL_ENERGY", _hdr(("hgen", "rwen", "slnten", "rylen")), _row((2, 2, 2, 2))]
    for name in ("RCFORC", "RBDOUT", "GLSTAT", "NODOUT"):
        out += [f"*DATABASE_{name}", output, _row((every, BINARY, 0, 1))]
    out += ["*DATABASE_HISTORY_NODE", _hdr(tuple(f"id{i}" for i in range(1, 9))), _row((track_node(inp),)),
            "*DATABASE_BINARY_D3PLOT", _hdr(("dt", "lcdt", "beam", "npltc", "psetid")),
            _row((end / D3PLOT_STATES, 0, 0, 0, 0)), *_top_platen_lines(inp)]
    for path in includes:
        out += ["*INCLUDE", path]
    out.append("*END")
    _check_lines(out, "main.k")
    return "\n".join(out) + "\n"


def output_mapping(inp: CompressionDeckInput) -> OutputMapping:
    """준정적: 하중 `punch_force`(아래 평판 반력 N), 변위 `punch_displacement`(위 평판이 내려온 거리 mm) — 이름은 굽힘 시험과
    같다. 충격: 같은 자리·부호의 `contact_force`·`impactor_displacement`(CHIT와 같은 이름), 곡선 F–t와 F–δ(판독기는 변위가
    늘어나는 구간만 읽어 되튐 전까지)."""
    if inp.load.kind == INITIAL:
        names = ("contact_force", "impactor_displacement")
        curves: tuple[tuple[str, str, str], ...] = (("force_time", "time", names[0]),
                                                     ("force_displacement", names[1], names[0]))
    else:
        names = ("punch_force", "punch_displacement")
        curves = (("force_displacement", names[1], names[0]),)
    force = ChannelMap(names[0], "rcforc", FORCE_CONTACT, "z", FORCE_SIGN)
    moved = ChannelMap(names[1], "nodout", track_node(inp), "z", DISP_SIGN, rigid_pid=PART_IDS["platen_top"])
    return OutputMapping((force, moved), curves)


def meta_of(inp: CompressionDeckInput) -> dict[str, object]:
    """덱 메타에 더하는 압축 칸(위 평판 질량·밀도, 하중)."""
    return {"compression": {"shape": shape_name(inp.assembly) or None,
                            "load": to_jsonable(inp.load), "platen_top_mass_t": inp.load.mass_t,
                            "platen_top_density": top_density(inp),
                            "platen_volume_mm3": inp.assembly.platen_volume_mm3}}


def deck_input(case: SimulationCase) -> CompressionDeckInput:
    """압축 케이스 → 덱 입력."""
    asm = case.geometry.compression
    if asm is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "압축 시험이 아닌 케이스입니다")
    load = case.setup.load
    return CompressionDeckInput(asm, case.mesh, case.card_context.mid_map,
                                load_of(load.velocity_mm_s, load.end_time_s, load.impactor_mass_t, load.dt2ms_s, load.kind))


def _imported_source(files, model: ImportedModel | None) -> bytes | None:
    """가져온 모델의 원본 .k 바이트(PKG 보관 폴더, sha 확인). 압축 시편이면 None."""
    if model is None:
        return None
    rel = package_source_rel(model.package_id, model.source_sha256)
    if not files.exists(rel):
        raise MatfitError(ErrorCode.NOT_FOUND, f"가져온 모델 원본 없음: {rel}", detail=(("path", rel),))
    return files.read_bytes(rel, model.source_sha256)


def build(files, case: SimulationCase, bundle, request: OutputRequest, target: WorkspaceRef) -> DeckRef:
    """`deck.py` `LsDynaDeckBuilder.build`의 압축 갈래(단위·메쉬 검사·잠금·재료 인코딩은 거기서 끝났다).
    `model.k`(잡 폴더면 실행의 `models/m-<sha12>/`에 나눠 씀)·`material.k`·`main.k`·메타를 쓴다."""
    inp = deck_input(case)
    check_laws(inp.assembly, {m.material: dict(m.fields) for m in case.material.materials})
    text = model_text(inp, _imported_source(files, inp.assembly.imported)).encode("utf-8")
    if case.material.raw_cards:   # 원본 재료카드 곡선·표 ID가 덱 전체에서 유일한지(단계 18)
        check_curve_ids(bundle.text.encode("utf-8"), ((MODEL_FILE, text),))
    key = sha256_bytes(text)      # model.k는 하중 속도·시간과 무관해 글이 같으면 나눠 쓴다
    m = _RUN_JOB_RE.match(target.path)
    if m is not None:
        shared = f"{m.group(1)}/models/m-{key[:12]}/{MODEL_FILE}"
        rel = posixpath.relpath(shared, target.path)
    else:
        shared = f"{target.path}/{MODEL_FILE}"
        rel = MODEL_FILE
    if files.exists(shared) and files.read_bytes(shared) == text:
        model_ref = ArtifactRef(f"lsdyna_model-{key[:12]}", shared, "lsdyna_model", 1, key)
    else:
        model_ref = files.write_bytes_atomic(shared, text, kind="lsdyna_model")
    if len(rel) > 78:  # include 경로가 길면 잡 폴더에 복사
        rel = MODEL_FILE
        model_ref = files.write_bytes_atomic(f"{target.path}/{MODEL_FILE}", text, kind="lsdyna_model")
    mat = files.write_bytes_atomic(f"{target.path}/{MATERIAL_FILE}", bundle.text.encode("utf-8"), kind="lsdyna_material")
    main = files.write_bytes_atomic(f"{target.path}/{MAIN_FILE}", main_text(inp, (rel, MATERIAL_FILE)).encode("utf-8"),
                                    kind="lsdyna_main")
    meta = {"end_time_s": case.setup.load.end_time_s, "model": rel, "model_sha256": model_ref.sha256,
            "material_sha256": mat.sha256, "encoder_version": bundle.encoder_version,
            "test_id": case.setup.test_id, "impactor": to_jsonable(case.setup.impactor), **meta_of(inp)}
    files.write_json_atomic(f"{target.path}/{META_FILE}", meta, kind="lsdyna_deck_meta")
    fp = content_hash({"main": main.sha256, "model": model_ref.sha256, "material": mat.sha256})
    return DeckRef(main, (model_ref, mat), output_mapping(inp), fp)


__all__ = ["CONTACT_IDS", "CompressionDeckInput", "DISP_SIGN", "FORCE_CONTACT", "FORCE_SIGN", "IMPORTED_IDS", "MID_PLATEN",
           "build", "deck_input", "imported_package", "main_text", "meta_of", "model_text", "output_mapping", "shape_name",
           "top_density", "track_node"]
