"""단계 8 Q1: RigService(가져오기·역할·인터페이스·미리보기) — 실제 파일."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from dataclasses import replace

import pytest

import ap_pkg_matfit
from ap_pkg_matfit.application.rig_service import RigService, rig_json_path, rig_source_path
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.rig import ForceChannelSpec, RigInterface
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO

ROOT = Path(__file__).resolve().parents[2]
SKELETON = ROOT / "docs" / "reference" / "chit_rig_skeleton.k"
STANDIN = Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"
FULL_RIG = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna" / "chit_rig_skeleton10.k"
FIXED = {10007, 10011, 6534840, 6534842, 6534845}


@pytest.fixture
def svc(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    return RigService(LocalProjectFiles(root), LsDynaRigIO()), root


def test_import_preserves_source_and_writes_rig_json(svc):
    s, root = svc
    rec = s.import_rig(STANDIN, "chit_standin")
    raw = STANDIN.read_bytes()
    stored = (root / rig_source_path("chit_standin")).read_bytes()
    assert stored == raw and rec.rig_ref.sha256 == sha256_bytes(raw) == rec.model.sha256
    assert rec.rig_ref.path == "inputs/fixtures/chit_standin/rig.k"
    doc = json.loads((root / rig_json_path("chit_standin")).read_text(encoding="utf-8"))
    assert set(doc) == {"model", "config"}
    assert rec.model.rig_id == "chit_standin" and rec.config.rig_sha256 == rec.model.sha256
    assert s.get("chit_standin") == rec
    assert [r.model.rig_id for r in s.list()] == ["chit_standin"]
    assert dict(rec.config.roles) == {p.pid: "fixed" for p in rec.model.parts}      # CHIT 표준 5파트는 모두 고정
    data, inc = s.source("chit_standin")
    assert data == raw and inc == {}


def test_default_interface(svc):
    s, _ = svc
    itf = s.import_rig(STANDIN, "r1").config.interface
    assert itf.impact_axis == "-x" and itf.mount_pid == 10011
    # 하중 = SENSOR 파트만 자른 단면력(평면은 시험기 원본 *DATABASE_CROSS_SECTION_PLANE_ID 1, 이슈 #24)
    assert itf.force == ForceChannelSpec("section", 6534840, "x", 1.0,
                                         (-37.13, 39.9987, 40.2672, -36.13, 39.9987, 40.2672,
                                          -37.13, 41.9987, 43.2672))
    assert itf.mount_center == pytest.approx((-16.26, 40.00273, 38.39727))   # PCB가 없으면 POP_BODY bbox 중심


def test_import_errors(svc):
    s, _ = svc
    with pytest.raises(MatfitError) as e:
        s.import_rig(STANDIN, "Bad ID")
    assert e.value.code == ErrorCode.INVALID_INPUT
    s.import_rig(STANDIN, "r1")
    with pytest.raises(MatfitError) as e:
        s.import_rig(STANDIN, "r1")
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        s.import_rig(STANDIN.parent / "nope.k", "r2")
    assert e.value.code == ErrorCode.NOT_FOUND
    with pytest.raises(MatfitError) as e:
        s.get("r9")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_set_roles(svc):
    s, _ = svc
    s.import_rig(STANDIN, "r1")
    for roles in ({999: "fixed"}, {10011: "keep"}):
        with pytest.raises(MatfitError) as e:
            s.set_roles("r1", roles)
        assert e.value.code == ErrorCode.INVALID_INPUT
    rec = s.set_roles("r1", {6534845: "drop", 6534842: "replace"})
    roles = dict(rec.config.roles)
    assert roles[6534845] == "drop" and roles[6534842] == "replace" and roles[10011] == "fixed"
    assert [p for p, _ in rec.config.roles] == sorted(roles)
    assert s.get("r1").config == rec.config


def test_mount_role_change_repicks_mount(svc):
    """장착 파트를 대체로 되돌려도 막지 않고, 남은 fixed 파트에서 장착 파트를 다시 고른다(PCB는 뒤로)."""
    s, _ = svc
    rec = s.import_rig(FULL_RIG, "r1")              # 시험기 안에 PCB가 있는 덱
    names = {p.pid: p.name.strip().upper() for p in rec.model.parts}
    pcb = next(p for p, n in names.items() if n.startswith("PCB"))
    rec = s.set_roles("r1", {pcb: "fixed"})
    rec = s.set_interface("r1", replace(rec.config.interface, mount_pid=pcb))   # PCB가 장착 파트로 저장된 상태
    rec = s.set_roles("r1", {pcb: "replace"})
    m = rec.config.interface.mount_pid
    roles = dict(rec.config.roles)
    assert roles[pcb] == "replace" and m != pcb and roles[m] == "fixed" and names[m] == "POP_BODY"
    assert s.get("r1").config == rec.config
    rec = s.set_roles("r1", {m: "drop"})                # POP_BODY도 빼면 다른 fixed(PCB 아님)로
    m2 = rec.config.interface.mount_pid
    assert m2 not in (m, pcb) and dict(rec.config.roles)[m2] == "fixed"
    s.set_roles("r1", {p: "drop" for p in names})      # fixed가 하나도 없으면 장착 파트 없음
    assert s.get("r1").config.interface.mount_pid == 0


def test_set_interface(svc):
    s, _ = svc
    rec = s.import_rig(STANDIN, "r1")
    base = rec.config.interface
    bad = (dataclasses.replace(base, mount_pid=22),                          # replace 파트
           dataclasses.replace(base, mount_pid=12345),                       # 없는 PID
           dataclasses.replace(base, force=ForceChannelSpec("rig", 999)),   # 없는 cid
           dataclasses.replace(base, impact_axis="x"))                       # type: ignore[arg-type]
    for itf in bad:
        with pytest.raises(MatfitError) as e:
            s.set_interface("r1", itf)
        assert e.value.code == ErrorCode.INVALID_INPUT
    new = RigInterface("+z", 10007, (1.0, 2.0, 3.0), ForceChannelSpec("tip", 0, "z", -1.0))
    assert s.set_interface("r1", new).config.interface == new
    assert s.get("r1").config.interface == new


def test_skeleton_has_no_mesh_and_box_scene(svc):
    s, _ = svc
    rec = s.import_rig(SKELETON, "skeleton")
    assert rec.model.has_mesh is False
    assert rec.config.interface.mount_pid == 10011
    assert rec.config.interface.force == ForceChannelSpec("section", 6534840, "x", 1.0)   # 원본 단면 없음 → 평면 비움
    sc = s.scene("skeleton")
    assert sc.quads.shape == (0, 4)
    assert {pid for pid, _, _ in sc.boxes} == FIXED


def test_standin_scene_and_write_fixed(svc):
    s, _ = svc
    rec = s.import_rig(STANDIN, "r1")
    sc = s.scene("r1")
    assert sc.quads.shape[0] > 0 and sc.boxes == ()
    assert set(sc.face_part_ids.tolist()) == FIXED
    every = s.scene("r1", ("fixed", "replace", "drop"))
    assert set(every.face_part_ids.tolist()) == {p.pid for p in rec.model.parts}
    with pytest.raises(MatfitError):
        s.scene("r1", ("bogus",))  # type: ignore[arg-type]
    data, inc = s.source("r1")
    out, rep = LsDynaRigIO().write_fixed(data, inc, rec.config)
    assert rep.kept_parts == tuple(sorted(FIXED))


def test_import_with_include(svc, tmp_path):
    s, root = svc
    sub = tmp_path / "parts.k"
    sub.write_bytes(b"*KEYWORD\n*PART\nPOP_BODY\n         1         1         1\n*END\n")
    main = tmp_path / "main.k"
    main.write_bytes(b"*KEYWORD\n*INCLUDE\nparts.k\n*END\n")
    rec = s.import_rig(main, "inc", includes=[sub])
    assert [p.pid for p in rec.model.parts] == [1]
    assert rec.model.includes == (("parts.k", sha256_bytes(sub.read_bytes())),)
    assert (root / "inputs/fixtures/inc/includes/parts.k").read_bytes() == sub.read_bytes()
    data, inc = s.source("inc")
    assert inc == {"parts.k": sub.read_bytes()}
    assert rec.config.interface.mount_pid == 1
