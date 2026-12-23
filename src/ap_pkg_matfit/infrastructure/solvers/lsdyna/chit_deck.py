"""CHIT 시험 LS-DYNA 덱(단계 8, Q4): `rig_fixed.k`(레시피) + `model.k`(레시피) + `case.k`(케이스) + `material.k`(후보).

- `model.k`는 시험 레시피와 MID 매핑에만 의존한다(케이스 v0·질량·종료 시간, 후보 재료와 무관 → 잡끼리 공유).
  생성 파트의 절점·요소·단면·파트·고정구/PCB `*MAT_ELASTIC_TITLE`·파트 세트·세그먼트 세트·이력 절점·접촉.
- `case.k`는 종료 시간·ASCII 출력·팁 재료(ro = 질량 / 팁 메쉬 체적)·Hourglass·초기속도.
- 접촉 ID(cid = ids.contact + k): k0 고정구 ↔ 장착 파트(TIED), k1 PCB 바닥 segment set ↔ 고정구(`ContactOptions.board`),
  k2 패키지 바닥 ↔ PCB(TIED OFFSET), k3 팁 앞면 ↔ 대상(패키지 층 + PCB, AUTOMATIC), k4~ 비접합 층 경계(같은 블록
  안), 그 뒤 후면 압축 홈, 그 뒤 다단 블록 TIED(블록 인덱스 순, 단계 16 PR B).
- 파트 세트(sid = ids.set + 100 + j): j0 고정구, j1 PCB, j2 대상(층 + PCB), j3 장착 rig 파트.
- 하중 채널이 센서 단면(`ForceChannelSpec.contact == "section"`)이면 model.k에 센서 파트 하나만 담은 파트 세트
  (sid = ids.set + `SET_SECTION_PARTS`)와 `*DATABASE_CROSS_SECTION_PLANE_ID`(csid `SECTION_CSID`)를, case.k에
  `*DATABASE_SECFORC`를 넣는다. 시험기 원본 단면은 `*DATABASE_`라 rig_fixed.k에서 빠지므로 세트 범위가 겹치지 않는다.

케이스 Time step(`LoadSpec.dt2ms_s`, 하중 키 `dt2ms`)이 있으면 잡 덱의 rig_fixed.k 사본에서 `*CONTROL_TIMESTEP` 첫 카드
DT2MS 칸만 바꾼다(`rig_with_dt2ms`, 레시피의 rig_fixed.k·해시는 그대로). 시험기에 그 카드가 없으면 case.k에 더한다.
지정이 없으면(None) 덱은 예전과 바이트까지 같다.

실제 LS-DYNA로 실행 검증하지 않았다(계약 §5): `_ID` 접촉의 rcforc 행이 cid로 나오는지, TIED 센서 접촉 힘
부호, 세그먼트 세트 ↔ 파트 세트 TIED_OFFSET 동작은 실파일 1건으로 확정해야 한다.
"""
from __future__ import annotations

import posixpath
import re
from collections.abc import Mapping, Sequence

import numpy as np

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.ports import (
    ChannelMap, DeckRef, MaterialEncoder, OutputMapping, SimulationCase,
)
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.chit_geometry import PCB, PLATE, SUPPORT_L, SUPPORT_R
from ap_pkg_matfit.domain.chit_mesh import (
    GROOVE_CONTACT_IMPORTED, GROOVE_PSET, MID_FIXTURE_OFFSET, N_FIXED_CONTACTS, SET_PART_LIST_OFFSET,
    part_volume,
)
from ap_pkg_matfit.domain.chit_spec import ElasticSpec, RigRecipe
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.friction import friction_fields
from ap_pkg_matfit.domain.geometry import is_imported
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.domain.mesh import MeshResult, PartInfo
from ap_pkg_matfit.domain.package_import import package_source_rel
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.domain.rig import frame
from ap_pkg_matfit.domain.tests import IMPACTOR_PRESETS, OutputRequest

from ...files.project_files import LocalProjectFiles
from .material_cards import format_field
from .raw_cards import check_curve_ids

MAIN_FILE = "main.k"
RIG_FILE = "rig_fixed.k"
MODEL_FILE = "model.k"
CASE_FILE = "case.k"
MATERIAL_FILE = "material.k"
META_FILE = "deck_meta.json"
RECIPES_DIR = "test_recipes"
STEEL = (7.85e-9, 2.1e5, 0.3)          # 강체 팁 E·ν(ro는 질량으로 정함)
HOURGLASS = (6, 0.1)                   # ihq, qm (stage7 변형체 임팩터와 같은 값)
# 파트 세트 순번(ids.set + SET_PART_LIST_OFFSET + j)
PSET_FIXTURE, PSET_PCB, PSET_TARGET, PSET_MOUNT = 0, 1, 2, 3
SET_SECTION_PARTS = 4                  # 센서 단면 파트 세트 = ids.set + 4(예약 범위 안, 세그먼트 세트 0~3 다음)
SECTION_CSID = 1                       # 생성 단면 ID(= secforc ids)
# 접촉 순번(ids.contact + k)
K_MOUNT, K_BOARD, K_PACKAGE, K_TIP = 0, 1, 2, 3
_RUN_JOB_RE = re.compile(r"^(runs/[^/]+)/jobs/")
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


# ---------------------------------------------------------------- 레시피 → 파트 배치

class _Parts:
    """메쉬 파트(Q2 순서: 비층 상자, 층, 팁)와 레시피 ID 기저에서 PID·MID·세트·접촉 ID를 정한다."""

    def __init__(self, recipe: RigRecipe, mesh: MeshResult) -> None:
        ids = recipe.ids
        self.recipe = recipe
        self.parts: list[PartInfo] = list(mesh.parts)
        self.layers = [p for p in self.parts if p.role == "layer"]
        self.nonlayer = [p for p in self.parts if p.role != "layer"]
        self.fixtures = [p for p in self.parts if p.role == "fixture"]
        boards = [p for p in self.parts if p.role == "board"]
        tips = [p for p in self.parts if p.role == "impactor"]
        self.rig_board = int(recipe.chit.rig_board_pid)     # > 0: 시험기 PCB를 그대로 쓴다(생성 지그·PCB 없음)
        if self.rig_board:
            ok = not boards and not self.fixtures and len(tips) == 1 and bool(self.layers)
        else:
            ok = len(boards) == 1 and len(tips) == 1 and bool(self.fixtures) and bool(self.layers)
        if not ok:
            raise MatfitError(ErrorCode.INVALID_INPUT, "CHIT 메쉬 파트 구성이 올바르지 않다(고정구·PCB·층·팁)")
        self.pcb = boards[0] if boards else None
        self.tip = tips[0]
        self.pcb_pid = self.rig_board or self.pcb.part_id  # type: ignore[union-attr]
        self.mid = {p.part_id: ids.mid + MID_FIXTURE_OFFSET + k for k, p in enumerate(self.nonlayer)}
        self.pset = {j: ids.set + SET_PART_LIST_OFFSET + j for j in (PSET_FIXTURE, PSET_PCB, PSET_TARGET, PSET_MOUNT)}
        self.cid = {k: ids.contact + k for k in range(N_FIXED_CONTACTS)}
        self.sets = {s.name: s for s in mesh.segment_sets}
        self.node_sets = {s.name: s for s in mesh.node_sets}

    def tip_mid(self) -> int:
        return self.mid[self.tip.part_id]

    def tip_node(self) -> int:
        ns = self.node_sets.get("tip_history")
        if ns is None or ns.node_ids.size != 1:
            raise MatfitError(ErrorCode.INVALID_INPUT, "팁 이력 절점 세트(tip_history)가 없다")
        return int(ns.node_ids[0])

    def unbonded_pairs(self) -> list[tuple[PartInfo, PartInfo]]:
        layers = self.recipe.package.layers
        if [la.name for la in layers] != [p.name for p in self.layers]:
            raise MatfitError(ErrorCode.INVALID_INPUT, "시험 레시피의 패키지 층과 메쉬 층 이름·순서가 다르다")
        return [(self.layers[i - 1], self.layers[i]) for i in range(1, len(layers))
                if not layers[i].bonded_to_below and layers[i].block == layers[i - 1].block]


def _fixture_material(recipe: RigRecipe, part: PartInfo) -> ElasticSpec:
    spec = recipe.chit
    if part.name == PCB:
        return spec.pcb.material
    if part.name in (SUPPORT_L, SUPPORT_R) and spec.supports is not None:
        return spec.supports.material
    if part.name == PLATE and spec.plate is not None:
        return spec.plate.material
    raise MatfitError(ErrorCode.INVALID_INPUT, f"고정구 파트 재료를 시험 레시피에서 찾을 수 없다: {part.name}")


def tip_elastic(recipe: RigRecipe) -> tuple[float, float, bool] | None:
    """팁 재질(레시피) → 변형체 (E MPa, ν, hourglass). rigid면 None. 규칙은 stage7 `impactor_elastic`과 같다."""
    imp = recipe.chit.tip.material
    if imp.material == "rigid":
        return None
    preset = IMPACTOR_PRESETS.get(imp.material)
    e = imp.e_mpa if imp.e_mpa is not None else (preset[0] if preset else None)
    nu = imp.nu if imp.nu is not None else (preset[1] if preset else None)
    if e is None or nu is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"팁 재질 {imp.material}의 E·ν가 없다")
    hg = imp.hourglass if imp.hourglass is not None else imp.material == "urethane"
    return float(e), float(nu), bool(hg)


def _check_ids(mesh: MeshResult) -> None:
    for name, arr in (("node", mesh.node_ids), ("element", mesh.element_ids), ("part", mesh.element_part_ids)):
        if arr.size and (int(arr.min()) < 1 or len(str(int(arr.max()))) > 8):
            raise MatfitError(ErrorCode.CARD_INVALID, f"{name} ID가 8자 필드에 들어가지 않는다")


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


def _friction(recipe: RigRecipe) -> tuple[float, float | None, float]:
    """레시피 마찰(정적 μs, 동적 μd(None = μs), 감쇠 DC) — AUTOMATIC 접촉(팁↔대상·비접합 층·홈·PCB↔고정구)에 쓴다."""
    c = recipe.chit.contacts
    return (float(c.friction), None if c.friction_dynamic is None else float(c.friction_dynamic),
            float(c.friction_decay))


def _part_list(sid: int, title: str, pids: Sequence[int]) -> list[str]:
    out = ["*SET_PART_LIST", f"$# {title}", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
           _row((sid, 0.0, 0.0, 0.0, 0.0)), _hdr(tuple(f"pid{i}" for i in range(1, 9)))]
    for i in range(0, len(pids), 8):
        out.append(_row(tuple(int(p) for p in pids[i:i + 8])))
    return out


def _sets_and_contacts(lay: "_Parts", recipe: RigRecipe, seg_names: tuple[str, ...], *,
                       use_pcb_bottom: bool) -> list[str]:
    """파트 세트·세그먼트 세트·이력 절점·생성 접촉. 시험기 PCB를 쓰면(rig_board) 고정구·장착·PCB↔고정구 접촉은
    만들지 않는다: 시험기 쪽 조립(지그↔PCB 등)은 `rig_fixed.k`의 원본 접촉이 맡는다."""
    spec = recipe.chit
    L: list[str] = []
    if not lay.rig_board:
        L += _part_list(lay.pset[PSET_FIXTURE], "fixtures", [p.part_id for p in lay.fixtures])
    L += _part_list(lay.pset[PSET_PCB], "pcb", [lay.pcb_pid])
    L += _part_list(lay.pset[PSET_TARGET], "tip_target", [p.part_id for p in lay.layers] + [lay.pcb_pid])
    if not lay.rig_board:
        L += _part_list(lay.pset[PSET_MOUNT], "rig_mount", [int(recipe.rig.interface.mount_pid)])
    for name in seg_names:
        s = lay.sets.get(name)
        if s is None and name == "pcb_bottom":    # 이슈 #15 이전 레시피·시험기 PCB 사용: 세트 없음
            continue
        if s is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"세그먼트 세트 없음: {name}")
        L += ["*SET_SEGMENT", f"$# {s.name}", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
              _row((s.set_id, 0.0, 0.0, 0.0, 0.0)), _hdr(("n1", "n2", "n3", "n4"))]
        L += [_row(tuple(int(n) for n in seg)) for seg in np.asarray(s.segments).tolist()]
    L += _sensor_section(recipe)
    L += ["*DATABASE_HISTORY_NODE", _hdr(tuple(f"id{i}" for i in range(1, 9))), _row((lay.tip_node(),))]
    tied = "*CONTACT_TIED_SURFACE_TO_SURFACE_ID"
    auto = "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID"
    fric = _friction(recipe)
    if not lay.rig_board:
        L += _contact(tied, lay.cid[K_MOUNT], "matfit_fixture_mount", lay.pset[PSET_FIXTURE],
                      lay.pset[PSET_MOUNT], 2, 2)
        # PCB 쪽은 바닥면 segment set만(part set이면 윗면 절점이 PCB 두께만큼 떨어져 TIED 경고 대량, 이슈 #15)
        bottom = lay.sets.get("pcb_bottom") if use_pcb_bottom else None
        ssid, sstyp = (bottom.set_id, 0) if bottom is not None else (lay.pset[PSET_PCB], 2)
        if spec.contacts.board == "tied":
            L += _contact(tied, lay.cid[K_BOARD], "matfit_pcb_fixture", ssid, lay.pset[PSET_FIXTURE], sstyp, 2)
        else:
            L += _contact(auto, lay.cid[K_BOARD], "matfit_pcb_fixture", ssid, lay.pset[PSET_FIXTURE],
                          sstyp, 2, *fric)
    L += _contact("*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID", lay.cid[K_PACKAGE], "matfit_package_pcb",
                  lay.sets["package_bottom"].set_id, lay.pset[PSET_PCB], 0, 2)
    L += _contact(auto, lay.cid[K_TIP], "matfit_tip_target", lay.sets["tip_front"].set_id,
                  lay.pset[PSET_TARGET], 0, 2, *fric)
    return L


def section_plane(recipe: RigRecipe) -> tuple[float, ...]:
    """센서 단면 평면 9성분(xct..zct, xch..zch, xhev..zhev). 레시피 값이 없으면 센서 bbox 중심을 지나고
    법선 e_n(충격 반대 방향), 가장자리 방향 e_a인 평면."""
    force = recipe.rig.interface.force
    if force.section_plane:
        return tuple(float(v) for v in force.section_plane)
    part = next((p for p in recipe.rig_parts if p.pid == force.entity_id), None)
    if part is None or part.bbox is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"단면 센서 파트 {force.entity_id}가 시험기 고정 파트에 없다(bbox 없음)")
    lo, hi = np.asarray(part.bbox.lo, dtype=float), np.asarray(part.bbox.hi, dtype=float)
    c = 0.5 * (lo + hi)
    e_n, e_a, _ = (np.asarray(v, dtype=float) for v in frame(recipe.rig.interface.impact_axis))
    return tuple(float(v) + 0.0 for v in (*c, *(c + e_n), *(c + e_a)))


def section_sign(recipe: RigRecipe) -> float:
    """secforc 성분 → 하중 채널 부호. 단면 힘은 인장 양(+)으로 보고(실파일 미검증), 압축 하중이 양(+)이 되게
    법선의 해당 성분 부호를 뒤집는다: 부호 = force.sign × (−sign(n_c))."""
    force = recipe.rig.interface.force
    p = section_plane(recipe)
    n = np.asarray(p[3:6]) - np.asarray(p[0:3])
    nc = float(n["xyz".index(force.component)])
    if abs(nc) <= 1e-12 * max(1.0, float(np.linalg.norm(n))):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"단면 법선에 힘 성분 {force.component}가 없다")
    return float(force.sign) * (-1.0 if nc > 0 else 1.0)


def _sensor_section(recipe: RigRecipe) -> list[str]:
    """센서 파트 하나만 담은 파트 세트 + 단면 평면(하중 채널이 section일 때만)."""
    force = recipe.rig.interface.force
    if force.contact != "section":
        return []
    if force.entity_id not in {p.pid for p in recipe.rig_parts}:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"단면 센서 파트 {force.entity_id}가 시험기 고정 파트에 없다")
    sid = recipe.ids.set + SET_SECTION_PARTS
    p = section_plane(recipe)
    L = _part_list(sid, "sensor_section", [int(force.entity_id)])
    L += ["*DATABASE_CROSS_SECTION_PLANE_ID", "$#    csid  title", _f(SECTION_CSID) + "matfit_sensor_section",
          _hdr(("psid", "xct", "yct", "zct", "xch", "ych", "zch")), _row((sid, *p[0:6])),
          _hdr(("xhev", "yhev", "zhev", "lenl", "lenm", "id", "itype")), _row((*p[6:9], 0.0, 0.0, 0, 0))]
    return L


def _block_tied(lay: "_Parts", recipe: RigRecipe, cid0: int) -> list[str]:
    """다단 블록 TIED(계약 stage16b §4): 블록 인덱스 순으로 slave·master `*SET_SEGMENT`와
    `*CONTACT_TIED_SURFACE_TO_SURFACE_ID`(제목 matfit_block_<name>, sstyp = mstyp = 0, 마찰 0). cid = cid0 + (k − 1)."""
    L: list[str] = []
    for k, blk in enumerate(recipe.package.blocks[1:]):
        ids = []
        for role in ("slave", "master"):
            s = lay.sets.get(f"tied_{blk.name}_{role}")
            if s is None or not len(s.segments):
                raise MatfitError(ErrorCode.INVALID_INPUT, f"블록 {blk.name} TIED 세그먼트 세트({role})가 메쉬에 없다")
            L += ["*SET_SEGMENT", f"$# {s.name}", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
                  _row((s.set_id, 0.0, 0.0, 0.0, 0.0)), _hdr(("n1", "n2", "n3", "n4"))]
            L += [_row(tuple(int(n) for n in seg)) for seg in np.asarray(s.segments).tolist()]
            ids.append(s.set_id)
        L += _contact("*CONTACT_TIED_SURFACE_TO_SURFACE_ID", cid0 + k, f"matfit_block_{blk.name}",
                      ids[0], ids[1], 0, 0)
    return L


def _has_groove(recipe: RigRecipe) -> bool:
    """build_assembly와 같은 조건: 생성 받침판 + 후면 압축이면 받침판에 홈이 있다."""
    c = recipe.chit
    return c.rig_board_pid <= 0 and c.load_type == "compression" and c.side == "rear" and c.plate is not None


def _groove_contact(lay: "_Parts", recipe: RigRecipe, cid: int) -> list[str]:
    """후면 압축 받침판 홈: 패키지 층(part list) ↔ 받침판(고정구 part list) 자동 접촉(홈 바닥·옆벽)."""
    sid = recipe.ids.set + SET_PART_LIST_OFFSET + GROOVE_PSET
    L = _part_list(sid, "package_layers", [p.part_id for p in lay.layers])
    L += _contact("*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID", cid, "matfit_package_groove", sid,
                  lay.pset[PSET_FIXTURE], 2, 2, *_friction(recipe))
    return L


# ---------------------------------------------------------------- 공개 함수

def model_text(recipe: RigRecipe, mesh: MeshResult, mid_map: tuple[tuple[str, int], ...],
               package_source: bytes | None = None) -> str:
    """생성 파트 `model.k`(레시피·MID 매핑에만 의존). 층 MID = mid_map, 고정구·PCB·팁 = mid + 100 + k.
    가져온 패키지(kind=imported, 단계 9)는 원본 바이트(package_source)에서 재번호 카드를 옮긴다."""
    if is_imported(recipe.package):
        if package_source is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 패키지 model.k에는 원본 .k가 필요하다")
        return _imported_model_text(recipe, mesh, mid_map, package_source)
    lay = _Parts(recipe, mesh)
    mids = dict(mid_map)
    missing = sorted({str(p.material) for p in lay.layers if p.material not in mids})
    if missing:
        raise MatfitError(ErrorCode.CARD_INVALID, f"층 재료 MID 매핑 없음: {missing}")
    _check_ids(mesh)
    ids, spec = recipe.ids, recipe.chit
    secid = ids.secid
    elastic = tip_elastic(recipe)
    hgid = lay.tip_mid() if elastic is not None and elastic[2] else 0
    L: list[str] = ["*KEYWORD", "$ matfit chit model: generated parts (recipe only)"]
    L += ["*NODE", "$#" + "nid".rjust(6) + "".join(n.rjust(16) for n in ("x", "y", "z")) + "tc".rjust(8)
          + "rc".rjust(8)]
    for nid, (x, y, z) in zip(mesh.node_ids.tolist(), mesh.nodes.tolist()):
        L.append(_f(int(nid), 8) + _f(x, 16) + _f(y, 16) + _f(z, 16) + _f(0, 8) + _f(0, 8))
    L += ["*ELEMENT_SOLID", _hdr(("eid", "pid", "n1", "n2", "n3", "n4", "n5", "n6", "n7", "n8"), 8)]
    for eid, pid, conn in zip(mesh.element_ids.tolist(), mesh.element_part_ids.tolist(), mesh.elements.tolist()):
        L.append(_row((int(eid), int(pid), *(int(n) for n in conn)), 8))
    L += ["*SECTION_SOLID", _hdr(("secid", "elform", "aet")), _row((secid, int(spec.mesh.solid_elform), 0))]
    part_hdr = _hdr(("pid", "secid", "mid", "eosid", "hgid", "grav", "adpopt", "tmid"))
    L.append("*PART")
    for p in lay.parts:
        mid = mids[p.material] if p.role == "layer" else lay.mid[p.part_id]
        hg = hgid if p.role == "impactor" else 0
        L += ["$# title", p.name, part_hdr, _row((p.part_id, secid, mid, 0, hg, 0, 0, 0))]
    for p in lay.nonlayer:
        if p.role == "impactor":
            continue          # 팁 재료는 case.k(ro = 질량 / 체적)
        m = _fixture_material(recipe, p)
        L += ["*MAT_ELASTIC_TITLE", f"matfit_{p.name}", _hdr(("mid", "ro", "e", "pr", "da", "db", "k")),
              _row((lay.mid[p.part_id], m.rho, m.e_mpa, m.nu, 0.0, 0.0, 0.0))]
    L += _sets_and_contacts(lay, recipe, ("package_bottom", "tip_front", "pcb_bottom"), use_pcb_bottom=True)
    fric = _friction(recipe)
    pairs = lay.unbonded_pairs()
    for k, (lo, hi) in enumerate(pairs):
        L += _contact("*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID", ids.contact + N_FIXED_CONTACTS + k, f"matfit_layer_{lo.name}_{hi.name}"[:70],
                      hi.part_id, lo.part_id, 3, 3, *fric)
    if _has_groove(recipe):
        L += _groove_contact(lay, recipe, ids.contact + N_FIXED_CONTACTS + len(pairs))
    if recipe.package.blocks:       # 다단 블록: 홈 접촉 뒤, *END 앞
        L += _block_tied(lay, recipe, ids.contact + N_FIXED_CONTACTS + len(pairs) + int(_has_groove(recipe)))
    L.append("*END")
    _check_lines(L, "model.k")
    return "\n".join(L) + "\n"


def _imported_model_text(recipe: RigRecipe, mesh: MeshResult, mid_map: tuple[tuple[str, int], ...],
                         source: bytes) -> str:
    """가져온 패키지 `model.k`(계약 stage9 §3·§4). 생성 줄은 80자 검사, 원본에서 옮긴 줄은 원본 형식 그대로."""
    from .package_writer import imported_cards

    imp = recipe.package.imported
    assert imp is not None
    if sha256_bytes(source) != imp.source_sha256:
        raise MatfitError(ErrorCode.HASH_MISMATCH, "가져온 패키지 원본이 패키지 사양과 다르다")
    lay = _Parts(recipe, mesh)
    mids = dict(mid_map)
    ids, spec = recipe.ids, recipe.chit
    cards = imported_cards(source, imp.source_name, ids, imp)
    orig_of = {new: old for old, new in cards.pid_map.items()}
    links = {lk.pid: lk for lk in imp.links}
    orig_mid = {p.pid: p.mid for p in imp.parts}
    if sorted(orig_of) != sorted(p.part_id for p in lay.layers):
        raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 파트 재번호가 메쉬 파트와 다르다")
    missing = sorted({lk.material for lk in imp.links if lk.mode == "link" and lk.material not in mids})
    if missing:
        raise MatfitError(ErrorCode.CARD_INVALID, f"연결 재료 MID 매핑 없음: {missing}")
    _check_ids(mesh)
    secid = ids.secid
    elastic = tip_elastic(recipe)
    hgid = lay.tip_mid() if elastic is not None and elastic[2] else 0
    G: list[str] = []          # 생성 줄(80자 검사)
    L: list[str] = ["*KEYWORD", "$ matfit chit model: generated parts + imported package (recipe only)",
                    f"$ imported package {recipe.package.package_id} sha256 {imp.source_sha256[:12]}"]
    L += ["*NODE", "$#" + "nid".rjust(6) + "".join(n.rjust(16) for n in ("x", "y", "z")) + "tc".rjust(8)
          + "rc".rjust(8)]
    for nid, (x, y, z) in zip(mesh.node_ids.tolist(), mesh.nodes.tolist()):
        L.append(_f(int(nid), 8) + _f(x, 16) + _f(y, 16) + _f(z, 16) + _f(0, 8) + _f(0, 8))
    L += ["*ELEMENT_SOLID", _hdr(("eid", "pid", "n1", "n2", "n3", "n4", "n5", "n6", "n7", "n8"), 8)]
    for eid, pid, conn in zip(mesh.element_ids.tolist(), mesh.element_part_ids.tolist(), mesh.elements.tolist()):
        L.append(_row((int(eid), int(pid), *(int(n) for n in conn)), 8))
    G += L
    G += ["*SECTION_SOLID", _hdr(("secid", "elform", "aet")), _row((secid, int(spec.mesh.solid_elform), 0))]
    part_hdr = _hdr(("pid", "secid", "mid", "eosid", "hgid", "grav", "adpopt", "tmid"))
    G.append("*PART")
    for p in lay.parts:
        if p.role == "layer":
            old = orig_of[p.part_id]
            lk = links.get(old)
            if lk is not None and lk.mode == "link":
                mid = mids[lk.material]
            else:
                mid = cards.keep_mid[orig_mid[old]]
            G += ["$# title", p.name[:70], part_hdr,
                  _row((p.part_id, cards.part_secid[old], mid, 0, cards.part_hgid[old], 0, 0, 0))]
        else:
            mid = lay.mid[p.part_id]
            hg = hgid if p.role == "impactor" else 0
            G += ["$# title", p.name, part_hdr, _row((p.part_id, secid, mid, 0, hg, 0, 0, 0))]
    for p in lay.nonlayer:
        if p.role == "impactor":
            continue
        m = _fixture_material(recipe, p)
        G += ["*MAT_ELASTIC_TITLE", f"matfit_{p.name}", _hdr(("mid", "ro", "e", "pr", "da", "db", "k")),
              _row((lay.mid[p.part_id], m.rho, m.e_mpa, m.nu, 0.0, 0.0, 0.0))]
    G += _sets_and_contacts(lay, recipe, ("package_bottom", "tip_front"), use_pcb_bottom=False)
    if _has_groove(recipe):
        G += _groove_contact(lay, recipe, ids.contact + N_FIXED_CONTACTS + GROOVE_CONTACT_IMPORTED)
    _check_lines(G, "model.k")
    I: list[str] = ["$ ---- imported package cards (renumbered from source) ----"]
    I += cards.sections + cards.hourglass + cards.materials + cards.sets + cards.contacts
    for kind, oid, why in cards.dropped:
        I.append(f"$ dropped {kind} {oid}: {why}"[:80])
    return "\n".join(G + I + ["*END"]) + "\n"


def _sampling_dt(request: OutputRequest) -> float:
    for ch in request.channels:
        if ch.name == "contact_force":
            return ch.sampling_dt_s
    if request.channels:
        return request.channels[0].sampling_dt_s
    raise MatfitError(ErrorCode.INVALID_INPUT, "출력 채널 요청이 없다")


def tip_density(case: SimulationCase, recipe: RigRecipe) -> float:
    """팁 ro = 충격체 질량 / 팁 메쉬 체적(t/mm^3)."""
    mass = case.setup.load.impactor_mass_t
    if mass is None or mass <= 0:
        raise MatfitError(ErrorCode.INVALID_INPUT, "충격체 질량이 없다")
    vol = part_volume(case.mesh, _Parts(recipe, case.mesh).tip.part_id)
    if vol <= 0:
        raise MatfitError(ErrorCode.INVALID_INPUT, "팁 메쉬 체적이 0이다")
    return float(mass) / vol


def _velocity(recipe: RigRecipe, v0: float) -> tuple[float, float, float]:
    e_n = np.asarray(frame(recipe.rig.interface.impact_axis)[0], dtype=float)
    v = -float(v0) * e_n                                 # 충격 방향 = −e_n
    return tuple(float(c) + 0.0 for c in v)             # type: ignore[return-value]


def case_text(case: SimulationCase, recipe: RigRecipe, request: OutputRequest,
              timestep_dt2ms: float | None = None) -> str:
    """케이스 `case.k`: 종료 시간·출력·팁 재료(ro = m/V)·Hourglass·초기속도(v0 × 충격 방향).
    `timestep_dt2ms`가 있으면(시험기 .k에 `*CONTROL_TIMESTEP`이 없을 때만) 그 DT2MS로 카드를 더한다."""
    lay = _Parts(recipe, case.mesh)
    load = case.setup.load
    end = float(load.end_time_s)
    dt = float(recipe.chit.output_dt_s) if recipe.chit.output_dt_s is not None else _sampling_dt(request)
    ro = tip_density(case, recipe)
    elastic = tip_elastic(recipe)
    mid, pid = lay.tip_mid(), lay.tip.part_id
    vx, vy, vz = _velocity(recipe, load.velocity_mm_s)
    L: list[str] = ["*KEYWORD", "$ matfit chit case: termination, output, tip material, initial velocity"]
    L += ["*CONTROL_TERMINATION", _hdr(("endtim", "endcyc", "dtmin", "endeng", "endmas")),
          _row((end, 0, 0.0, 0.0, 0.0))]
    if timestep_dt2ms is not None:
        L += [TIMESTEP_KEYWORD, _hdr(("dtinit", "tssfac", "isdo", "tslimt", "dt2ms")),
              _row((0.0, 0.0, 0, 0.0, timestep_dt2ms))]
    for kw in ("*DATABASE_RCFORC", "*DATABASE_NODOUT", "*DATABASE_GLSTAT"):
        L += [kw, _hdr(("dt", "binary", "lcur", "ioopt")), _row((dt, 1, 0, 1))]
    if recipe.rig.interface.force.contact == "section":     # binout에서 읽는다(binary 3 = ASCII + binout)
        L += ["*DATABASE_SECFORC", _hdr(("dt", "binary", "lcur", "ioopt")), _row((dt, 3, 0, 1))]
    if elastic is None:
        e, pr = STEEL[1], STEEL[2]
        con1 = _CON1[recipe.rig.interface.impact_axis[1]]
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


def output_mapping(case: SimulationCase, recipe: RigRecipe) -> OutputMapping:
    """contact_force = rcforc(rig 센서 cid 또는 k3 팁 접촉) 또는 secforc(센서 단면),
    impactor_displacement = nodout tip_history(강체 팁이면 rigid_pid = 팁 PID)."""
    lay = _Parts(recipe, case.mesh)
    iface = recipe.rig.interface
    force = iface.force
    if force.contact == "section":
        fch = ChannelMap("contact_force", "secforc", SECTION_CSID, force.component, section_sign(recipe))
    else:
        cid = int(force.entity_id) if force.contact == "rig" else lay.cid[K_TIP]
        fch = ChannelMap("contact_force", "rcforc", cid, force.component, float(force.sign))
    axis = iface.impact_axis
    sign = -1.0 if axis.startswith("-") else 1.0
    rigid = lay.tip.part_id if tip_elastic(recipe) is None else 0   # 강체 팁: 팁 절점 변위 = 강체 변위(GPU rbdout)
    return OutputMapping(
        (fch,
         ChannelMap("impactor_displacement", "nodout", lay.tip_node(), axis[1], sign, rigid_pid=rigid)),
        (("force_time", "time", "contact_force"),
         ("force_displacement", "impactor_displacement", "contact_force")))


# ---------------------------------------------------------------- 덱 작성

def recipe_dir(recipe_id: str, recipe_hash: str) -> str:
    return f"{RECIPES_DIR}/{recipe_id}/{recipe_hash[:12]}"


def _load_recipe(files: LocalProjectFiles, case: SimulationCase) -> RigRecipe:
    rid, rh = case.case.test_recipe_id, case.case.test_recipe_hash
    if not rid or not rh:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case.case.case_id}에 시험 레시피 고정이 없다")
    rel = f"{recipe_dir(rid, rh)}/recipe.json"
    if not files.exists(rel):
        raise MatfitError(ErrorCode.NOT_FOUND, f"확정 시험 레시피 없음: {rid}@{rh[:12]}", detail=(("path", rel),))
    data = files.read_json(rel)
    if isinstance(data, Mapping) and "recipe_id" not in data and isinstance(data.get("recipe"), Mapping):
        data = data["recipe"]
    recipe: RigRecipe = decode(RigRecipe, data)
    if recipe.recipe_hash != rh or recipe.recipe_id != rid:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"시험 레시피 {rid}가 케이스에 고정된 값과 다르다")
    return recipe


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


def _main_text(rig_rel: str, model_rel: str) -> str:
    return (f"*KEYWORD\n*INCLUDE\n{rig_rel}\n*INCLUDE\n{model_rel}\n*INCLUDE\n{CASE_FILE}\n"
            f"*INCLUDE\n{MATERIAL_FILE}\n*END\n")


def build(files: LocalProjectFiles, encoder: MaterialEncoder, case: SimulationCase, request: OutputRequest,
          target: WorkspaceRef) -> DeckRef:
    """CHIT 잡 덱: main.k → rig_fixed.k, model.k, case.k, material.k."""
    from .deck import LsDynaDeckBuilder     # 지연 import(deck.py가 이 모듈을 import한다)

    if case.card_context.unit_system != U.REQUIRED_UNIT_SYSTEM:
        raise MatfitError(ErrorCode.INVALID_INPUT,
                          f"단위계는 {U.REQUIRED_UNIT_SYSTEM}만 허용: {case.card_context.unit_system}")
    if not case.mesh.ok:
        raise MatfitError(ErrorCode.INVALID_INPUT, "메쉬 검사 실패 모델로 덱을 만들 수 없다")
    LsDynaDeckBuilder(files, encoder)._check_lock(case)
    recipe = _load_recipe(files, case)
    if not recipe.rig_has_mesh:
        raise MatfitError(ErrorCode.INVALID_INPUT, "시험기 메쉬 없음 — LS-DYNA 실행 불가",
                          detail=(("recipe_id", recipe.recipe_id), ("rig_id", recipe.rig.rig_id)))
    src = None
    imp = recipe.package.imported
    if is_imported(recipe.package) and imp is not None:       # 단계 9: 원본은 inputs/packages에 보관
        rel = package_source_rel(recipe.package.package_id, imp.source_sha256)
        if not files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"가져온 패키지 원본 없음: {rel}")
        src = files.read_bytes(rel, imp.source_sha256)
    model = model_text(recipe, case.mesh, case.card_context.mid_map, package_source=src).encode("utf-8")
    if sha256_bytes(model) != recipe.model_sha256:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"model.k가 시험 레시피 {recipe.recipe_id}의 확정 당시와 다릅니다. 바깥에서 고쳤다면 [시험 레시피 확정]을 다시 하세요")
    rig_rel_src = f"{recipe_dir(recipe.recipe_id, recipe.recipe_hash)}/{RIG_FILE}"
    if not files.exists(rig_rel_src):
        raise MatfitError(ErrorCode.NOT_FOUND, f"rig_fixed.k 없음: {rig_rel_src}")
    rig = files.read_bytes(rig_rel_src)
    if sha256_bytes(rig) != recipe.rig_fixed_sha256:
        raise MatfitError(ErrorCode.HASH_MISMATCH, f"rig_fixed.k가 시험 레시피 {recipe.recipe_id}의 확정 당시와 다릅니다. 바깥에서 고쳤다면 [시험 레시피 확정]을 다시 하세요")
    dt2ms = case.setup.load.dt2ms_s          # 케이스 Time step: 잡 덱 사본의 시험기 카드만 바꾼다(레시피 해시 그대로)
    added_timestep = None
    if dt2ms is not None:
        rig, n_ts = rig_with_dt2ms(rig, dt2ms)
        added_timestep = None if n_ts else dt2ms
    bundle = encoder.encode(case.material, case.card_context)   # MID 범위·단위 검사 포함
    case_bytes = case_text(case, recipe, request, added_timestep).encode("utf-8")
    if case.material.raw_cards:   # 원본 재료카드 곡선·표 ID가 덱 전체(시험기 .k 포함)에서 유일한지(단계 18)
        check_curve_ids(bundle.text.encode("utf-8"), ((RIG_FILE, rig), (MODEL_FILE, model), (CASE_FILE, case_bytes)))
    mapping = output_mapping(case, recipe)

    m = _RUN_JOB_RE.match(target.path)
    key = content_hash({"recipe_hash": recipe.recipe_hash, "model_sha256": recipe.model_sha256})
    rig_sha = recipe.rig_fixed_sha256 if dt2ms is None else sha256_bytes(rig)
    rig_shared = f"{m.group(1)}/models/rig-{rig_sha[:12]}/{RIG_FILE}" if m else None
    model_shared = f"{m.group(1)}/models/m-{key[:12]}/{MODEL_FILE}" if m else None
    rig_ref, rig_rel = _shared(files, target, rig_shared, RIG_FILE, rig, "lsdyna_rig", True)
    model_ref, model_rel = _shared(files, target, model_shared, MODEL_FILE, model, "lsdyna_model", False)
    case_ref = files.write_bytes_atomic(f"{target.path}/{CASE_FILE}", case_bytes, kind="lsdyna_case")
    mat = files.write_bytes_atomic(f"{target.path}/{MATERIAL_FILE}", bundle.text.encode("utf-8"),
                                   kind="lsdyna_material")
    main = files.write_bytes_atomic(f"{target.path}/{MAIN_FILE}", _main_text(rig_rel, model_rel).encode("utf-8"),
                                    kind="lsdyna_main")
    meta = {
        "end_time_s": case.setup.load.end_time_s, "model": model_rel, "model_sha256": model_ref.sha256,
        "rig_fixed": rig_rel, "rig_fixed_sha256": recipe.rig_fixed_sha256, "case_sha256": case_ref.sha256,
        "material_sha256": mat.sha256, "encoder_version": bundle.encoder_version,
        "test_id": case.setup.test_id, "impactor": None,
        "recipe_id": recipe.recipe_id, "recipe_hash": recipe.recipe_hash}
    if dt2ms is not None:                    # 지정했을 때만(예전 덱 메타 바이트 불변)
        meta["dt2ms"] = dt2ms
    files.write_json_atomic(f"{target.path}/{META_FILE}", meta, kind="lsdyna_deck_meta")
    fp = content_hash({"main": main.sha256, "rig": rig_ref.sha256, "model": model_ref.sha256,
                       "case": case_ref.sha256, "material": mat.sha256})
    return DeckRef(main, (rig_ref, model_ref, case_ref, mat), mapping, fp)
