"""CHIT 시험 LS-DYNA 덱(단계 8, Q4): `rig_fixed.k`(레시피) + `model.k`(레시피) + `case.k`(케이스) + `material.k`(후보).

- `model.k`는 시험 레시피와 MID 매핑에만 의존한다(케이스 v0·질량·종료 시간, 후보 재료와 무관 → 잡끼리 공유).
  생성 파트의 절점·요소·단면·파트·고정구/PCB `*MAT_ELASTIC_TITLE`·파트 세트·세그먼트 세트·이력 절점·접촉.
- `case.k`는 종료 시간·ASCII 출력·팁 재료(ro = 질량 / 팁 메쉬 체적)·Hourglass·초기속도.
- 접촉 ID(cid = ids.contact + k): k0 고정구 ↔ 장착 파트(TIED), k1 PCB 바닥 segment set ↔ 고정구(`ContactOptions.board`),
  k2 패키지 바닥 ↔ PCB(TIED OFFSET), k3 팁 앞면 ↔ 대상(패키지 층 + PCB, AUTOMATIC), k4~ 비접합 층 경계(같은 블록
  안), 그 뒤 후면 압축 홈, 그 뒤 다단 블록 TIED(블록 인덱스 순, 단계 16 PR B).
- 파트 세트(sid = ids.set + 100 + j): j0 고정구, j1 PCB, j2 대상(층 + PCB), j3 장착 rig 파트.
- 직접 부착(`load_type="direct"`, 계약 stage35): 지그·PCB가 없어 PCB 자리에 장착 rig 파트(충격면)가 온다(j1, j2). k2는 붙임이면
  충격면에 닿는 면 ↔ 장착 파트(TIED OFFSET), 접촉만이면 패키지 층 전부(j4) ↔ 장착 파트(AUTOMATIC, 마찰). 붙임인데 닿지
  않는 파트가 충격면을 마주 보면(뒤집은 블록 PKG, 가져온 패키지) k0이 그 파트들 ↔ 장착 파트의 AUTOMATIC 접촉이다.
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

import re
from collections.abc import Mapping

import numpy as np

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.ports import DeckRef, MaterialEncoder, OutputMapping, SimulationCase
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.chit_geometry import PCB, PLATE, SUPPORT_L, SUPPORT_R
from ap_pkg_matfit.domain.chit_mesh import (
    GROOVE_CONTACT_IMPORTED, GROOVE_PSET, MID_FIXTURE_OFFSET, N_FIXED_CONTACTS, SET_PART_LIST_OFFSET,
)
from ap_pkg_matfit.domain.chit_spec import ElasticSpec, RigRecipe
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import is_imported, mold_indices, split_balls
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.domain.mesh import MeshResult, PartInfo
from ap_pkg_matfit.domain.package_import import package_source_rel
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.tests import OutputRequest

from ...files.project_files import LocalProjectFiles
from . import rig_deck
from .raw_cards import check_curve_ids
from .rig_deck import (  # noqa: F401 - 옮긴 이름을 예전 경로(chit_deck.<이름>)로도 쓴다
    HOURGLASS, SECTION_CSID, STEEL, TIMESTEP_KEYWORD, _artifact, _check_lines, _contact, _f, _hdr, _part_list, _row,
    _sampling_dt, _shared, rig_with_dt2ms,
)

MAIN_FILE = "main.k"
RIG_FILE = "rig_fixed.k"
MODEL_FILE = "model.k"
CASE_FILE = "case.k"
MATERIAL_FILE = "material.k"
META_FILE = "deck_meta.json"
RECIPES_DIR = "test_recipes"
# 파트 세트 순번(ids.set + SET_PART_LIST_OFFSET + j)
PSET_FIXTURE, PSET_PCB, PSET_TARGET, PSET_MOUNT = 0, 1, 2, 3
SET_SECTION_PARTS = 4                  # 센서 단면 파트 세트 = ids.set + 4(예약 범위 안, 세그먼트 세트 0~3 다음)
BALL_ELFORM = -1                       # 볼 배열의 볼 요소(굽힘 덱의 볼과 같은 완전 적분)
# 접촉 순번(ids.contact + k)
K_MOUNT, K_BOARD, K_PACKAGE, K_TIP = 0, 1, 2, 3
_RUN_JOB_RE = re.compile(r"^(runs/[^/]+)/jobs/")


# ---------------------------------------------------------------- 레시피 → 파트 배치

class _Parts:
    """메쉬 파트(Q2 순서: 비층 상자, 층, 팁)와 레시피 ID 기저에서 PID·MID·세트·접촉 ID를 정한다."""

    def __init__(self, recipe: RigRecipe, mesh: MeshResult) -> None:
        ids = recipe.ids
        self.recipe, self.mesh = recipe, mesh
        self.parts: list[PartInfo] = list(mesh.parts)
        self.layers = [p for p in self.parts if p.role == "layer"]
        self.nonlayer = [p for p in self.parts if p.role != "layer"]
        self.fixtures = [p for p in self.parts if p.role == "fixture"]
        boards = [p for p in self.parts if p.role == "board"]
        tips = [p for p in self.parts if p.role == "impactor"]
        self.direct = recipe.chit.load_type == "direct"
        # > 0: 생성 지그·PCB 없이 시험기 파트에 바로 놓는다(시험기 PCB, 직접 부착이면 장착 파트 = 충격면)
        self.rig_board = int(recipe.rig.interface.mount_pid if self.direct else recipe.chit.rig_board_pid)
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

    def untied(self) -> list[int]:
        """직접 부착의 붙임에서 충격면에 묶이지 않는데 충격면을 마주 볼 수 있는 층 파트. 적층 PKG와 전면 블록 PKG는 밑면 전체가
        묶이므로 없다(볼 배열은 볼만 묶이고 볼 사이로 위 층이 충격면을 마주 본다)."""
        pkg = self.recipe.package
        if not is_imported(pkg) and pkg.balls is None and not (len(pkg.blocks) > 1 and self.recipe.chit.side == "rear"):
            return []
        on = np.isin(self.mesh.elements, np.unique(self.sets["package_bottom"].segments)).any(axis=1)
        tied = set(np.unique(self.mesh.element_part_ids[on]).tolist())
        return [p.part_id for p in self.layers if p.part_id not in tied]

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
    """팁 재질(레시피) → 변형체 (E MPa, ν, hourglass). rigid면 None."""
    return rig_deck.tip_elastic(recipe.chit.tip.material)


def _check_ids(mesh: MeshResult) -> None:
    for name, arr in (("node", mesh.node_ids), ("element", mesh.element_ids), ("part", mesh.element_part_ids)):
        if arr.size and (int(arr.min()) < 1 or len(str(int(arr.max()))) > 8):
            raise MatfitError(ErrorCode.CARD_INVALID, f"{name} ID가 8자 필드에 들어가지 않는다")


def _friction(recipe: RigRecipe) -> tuple[float, float | None, float]:
    """레시피 마찰(정적 μs, 동적 μd(None = μs), 감쇠 DC) — AUTOMATIC 접촉(팁↔대상·비접합 층·홈·PCB↔고정구)에 쓴다."""
    c = recipe.chit.contacts
    return (float(c.friction), None if c.friction_dynamic is None else float(c.friction_dynamic),
            float(c.friction_decay))


def _sets_and_contacts(lay: "_Parts", recipe: RigRecipe, seg_names: tuple[str, ...], *,
                       use_pcb_bottom: bool) -> list[str]:
    """파트 세트·세그먼트 세트·이력 절점·생성 접촉. 시험기 PCB를 쓰면(rig_board) 고정구·장착·PCB↔고정구 접촉은
    만들지 않는다: 시험기 쪽 조립(지그↔PCB 등)은 `rig_fixed.k`의 원본 접촉이 맡는다."""
    spec = recipe.chit
    L: list[str] = []
    if not lay.rig_board:
        L += _part_list(lay.pset[PSET_FIXTURE], "fixtures", [p.part_id for p in lay.fixtures])
    L += _part_list(lay.pset[PSET_PCB], "rig_mount" if lay.direct else "pcb", [lay.pcb_pid])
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
    if lay.direct:
        L += _direct_contacts(lay, recipe)
    else:
        L += _contact("*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID", lay.cid[K_PACKAGE], "matfit_package_pcb",
                      lay.sets["package_bottom"].set_id, lay.pset[PSET_PCB], 0, 2)
    L += _contact(auto, lay.cid[K_TIP], "matfit_tip_target", lay.sets["tip_front"].set_id,
                  lay.pset[PSET_TARGET], 0, 2, *fric)
    return L


def section_plane(recipe: RigRecipe) -> tuple[float, ...]:
    """레시피 시험기의 센서 단면 평면 9성분."""
    return rig_deck.section_plane(recipe.rig, recipe.rig_parts)


def section_sign(recipe: RigRecipe) -> float:
    """secforc 성분 → 하중 채널 부호."""
    return rig_deck.section_sign(recipe.rig, recipe.rig_parts)


def _sensor_section(recipe: RigRecipe) -> list[str]:
    """센서 단면 카드(하중 채널이 section일 때만). 파트 세트 = ids.set + `SET_SECTION_PARTS`."""
    return rig_deck._sensor_section(recipe.rig, recipe.rig_parts, recipe.ids.set + SET_SECTION_PARTS)


def _block_tied(lay: "_Parts", recipe: RigRecipe, cid0: int) -> list[str]:
    """다단 블록 TIED(계약 stage16b §4): 블록 인덱스 순으로 slave·master `*SET_SEGMENT`와
    `*CONTACT_TIED_SURFACE_TO_SURFACE_ID`(제목 matfit_block_<name>, sstyp = mstyp = 0, 마찰 0). cid = cid0부터 차례로.
    몰딩 안 블록은 몰딩과 절점을 공유하므로 카드가 없다(밑면은 몰딩의 slave 면에 들어 있다, 계약 stage34 §3)."""
    L: list[str] = []
    pkg = split_balls(recipe.package)
    inside = mold_indices(pkg)
    for k, blk in enumerate(b for b, m in zip(pkg.blocks[1:], inside[1:]) if m < 0):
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


def _direct_contacts(lay: "_Parts", recipe: RigRecipe) -> list[str]:
    """직접 부착의 패키지 ↔ 충격면(장착 파트) 접촉. 접촉만이면 층 전부를 자동 접촉으로 두어 눌리거나 튀어도 맞는다. 붙임이면 닿는
    면을 묶고, 닿지 않는 파트(뒤집은 블록 PKG의 낮은 블록, 가져온 패키지의 솔더볼 사이)는 내려앉을 때 충격면을 뚫지 않게 자동
    접촉을 더한다."""
    auto, fric = "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID", _friction(recipe)
    sid, mount = recipe.ids.set + SET_PART_LIST_OFFSET + GROOVE_PSET, lay.pset[PSET_PCB]
    if recipe.chit.direct_contact == "automatic":
        L = _part_list(sid, "package_layers", [p.part_id for p in lay.layers])
        return L + _contact(auto, lay.cid[K_PACKAGE], "matfit_package_mount", sid, mount, 2, 2, *fric)
    L = _contact("*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID", lay.cid[K_PACKAGE], "matfit_package_mount",
                 lay.sets["package_bottom"].set_id, mount, 0, 2)
    free = lay.untied()
    if free:
        L += _part_list(sid, "package_untied", free)
        L += _contact(auto, lay.cid[K_MOUNT], "matfit_package_mount_gap", sid, mount, 2, 2, *fric)
    return L


def _has_groove(recipe: RigRecipe) -> bool:
    """build_assembly와 같은 조건: 생성 받침판 + 후면 압축이면 받침판에 홈이 있다."""
    c = recipe.chit
    return c.rig_board_pid <= 0 and c.load_type == "compression" and c.side == "rear" and c.plate is not None


def groove_contact_id(recipe: RigRecipe) -> int | None:
    """받침판 홈 접촉의 번호(홈이 없으면 None). 적층 패키지는 붙지 않은 층 경계의 접촉 다음, 가져온 패키지는 원본 접촉 대역 다음이다."""
    if not _has_groove(recipe):
        return None
    first = recipe.ids.contact + N_FIXED_CONTACTS
    if is_imported(recipe.package):
        return first + GROOVE_CONTACT_IMPORTED
    layers = recipe.package.layers
    return first + sum(1 for lo, hi in zip(layers, layers[1:]) if not hi.bonded_to_below and hi.block == lo.block)


def _groove_contact(lay: "_Parts", recipe: RigRecipe, cid: int) -> list[str]:
    """후면 압축 받침판 홈: 패키지 층(part list) ↔ 받침판(고정구 part list) 자동 접촉(홈 바닥·옆벽). TIED가 아니므로
    음각 오프셋으로 둔 틈은 처음에 힘을 전하지 않고, PCB가 휘어 틈이 닫히면 그때부터 받친다."""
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
    balls = lay.layers[0].part_id if recipe.package.balls is not None else 0      # 볼 하나 = 요소 하나 → 완전 적분
    if balls:
        L.append(_row((secid + 1, BALL_ELFORM, 0)))
    part_hdr = _hdr(("pid", "secid", "mid", "eosid", "hgid", "grav", "adpopt", "tmid"))
    L.append("*PART")
    for p in lay.parts:
        mid = mids[p.material] if p.role == "layer" else lay.mid[p.part_id]
        hg = hgid if p.role == "impactor" else 0
        L += ["$# title", p.name, part_hdr, _row((p.part_id, secid + (p.part_id == balls), mid, 0, hg, 0, 0, 0))]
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
    if (groove := groove_contact_id(recipe)) is not None:
        L += _groove_contact(lay, recipe, groove)
    if recipe.package.blocks or recipe.package.balls:       # 다단 블록·볼 배열: 홈 접촉 뒤, *END 앞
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
    if (groove := groove_contact_id(recipe)) is not None:
        G += _groove_contact(lay, recipe, groove)
    _check_lines(G, "model.k")
    I: list[str] = ["$ ---- imported package cards (renumbered from source) ----"]
    I += cards.sections + cards.hourglass + cards.materials + cards.sets + cards.contacts
    for kind, oid, why in cards.dropped:
        I.append(f"$ dropped {kind} {oid}: {why}"[:80])
    return "\n".join(G + I + ["*END"]) + "\n"


def tip_density(case: SimulationCase, recipe: RigRecipe) -> float:
    """팁 ro = 충격체 질량 / 팁 메쉬 체적(t/mm^3)."""
    return rig_deck.tip_density(case, _Parts(recipe, case.mesh).tip.part_id)


def _velocity(recipe: RigRecipe, v0: float) -> tuple[float, float, float]:
    return rig_deck._velocity(recipe.rig, v0)


def case_text(case: SimulationCase, recipe: RigRecipe, request: OutputRequest,
              timestep_dt2ms: float | None = None) -> str:
    """케이스 `case.k`(`rig_deck.case_text`): 종료 시간·출력·팁 재료·Hourglass·초기속도."""
    lay = _Parts(recipe, case.mesh)
    return rig_deck.case_text(case, recipe.rig, recipe.chit.tip.material, request, timestep_dt2ms,
                              title="matfit chit case", tip_pid=lay.tip.part_id, tip_mid=lay.tip_mid(),
                              output_dt_s=recipe.chit.output_dt_s)


def output_mapping(case: SimulationCase, recipe: RigRecipe) -> OutputMapping:
    """하중·팁 변위 채널(`rig_deck.output_mapping`). 하중이 팁 접촉이면 k3."""
    lay = _Parts(recipe, case.mesh)
    return rig_deck.output_mapping(recipe.rig, recipe.rig_parts, recipe.chit.tip.material, tip_pid=lay.tip.part_id,
                                   tip_node=lay.tip_node(), tip_cid=lay.cid[K_TIP])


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
