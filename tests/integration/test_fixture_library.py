"""시험기·지그 전역 라이브러리(FixtureLibrary)와 프로젝트 참조(ProjectRigs) — 실제 파일."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

import ap_pkg_matfit
from ap_pkg_matfit.application import rig_service
from ap_pkg_matfit.application.rig_library import FixtureLibrary, ProjectRigs
from ap_pkg_matfit.application.rig_service import RigService
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO

STANDIN = Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"
FULL_RIG = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna" / "chit_rig_skeleton10.k"


@pytest.fixture
def env(tmp_path):
    io = LsDynaRigIO()
    lib_root, proj = tmp_path / "lib", tmp_path / "proj"
    lib_root.mkdir()
    proj.mkdir()
    lib = FixtureLibrary(LocalProjectFiles(lib_root), io)
    return lib, ProjectRigs(LocalProjectFiles(proj), io, lib), lib_root, proj, io


def test_register_rig_and_jig_no_overwrite(env):
    lib, _rigs, root, _p, _io = env
    rec = lib.register("rig", FULL_RIG, "rig_a")
    lib.register("jig", STANDIN, "jig_a")
    assert (root / "rigs/rig_a/rig.k").read_bytes() == FULL_RIG.read_bytes()
    assert (root / "jigs/jig_a/rig.k").exists()
    assert [e.record.model.rig_id for e in lib.entries("jig")] == ["jig_a"]
    assert rec.model.sha256
    with pytest.raises(MatfitError):
        lib.register("rig", STANDIN, "rig_a")


def test_remove_keeps_file_and_blocks_reuse(env):
    lib, *_ = env
    root = env[2]
    lib.register("rig", FULL_RIG, "rig_a")
    lib.remove("rig", "rig_a")
    assert not lib.entries("rig") and (root / "rigs/rig_a/rig.k").exists()
    with pytest.raises(MatfitError):
        lib.register("rig", FULL_RIG, "rig_a")


def test_builtin_seed_refresh_and_not_removable(env, tmp_path):
    lib, *_ = env
    a = lib.ensure_builtin("chit_standin", STANDIN)
    assert lib.ensure_builtin("chit_standin", STANDIN).model.sha256 == a.model.sha256
    newer = tmp_path / "newer.k"
    newer.write_bytes(FULL_RIG.read_bytes())
    assert lib.ensure_builtin("chit_standin", newer).model.sha256 != a.model.sha256   # 프로그램이 갱신
    with pytest.raises(MatfitError):
        lib.remove("rig", "chit_standin")
    with pytest.raises(MatfitError):
        lib.register("rig", FULL_RIG, "chit_standin")


def test_project_sees_library_and_overlay_stays_in_project(env):
    lib, rigs, root, proj, _io = env
    lib.ensure_builtin("chit_standin", STANDIN)
    lib.register("rig", FULL_RIG, "rig_a")
    assert {r.model.rig_id for r in rigs.list()} == {"chit_standin", "rig_a"}
    assert rigs.origin("chit_standin") == "builtin" and rigs.origin("rig_a") == "library"
    before = (root / "rigs/rig_a/rig.json").read_bytes()
    rec = rigs.get("rig_a")
    pid, role = next((p, r) for p, r in rec.config.roles if r == "fixed")
    out = rigs.set_roles("rig_a", {pid: "drop"})
    assert dict(out.config.roles)[pid] == "drop"
    assert dict(rigs.get("rig_a").config.roles)[pid] == "drop"
    assert (root / "rigs/rig_a/rig.json").read_bytes() == before          # 라이브러리는 그대로
    assert json.loads((proj / "inputs/rig_refs/rig_a.json").read_text(encoding="utf-8"))["rig_sha256"]
    assert rigs.source("rig_a")[0] == FULL_RIG.read_bytes()
    assert rigs.scene("rig_a") is not None
    # 다른 프로젝트는 라이브러리 기본 역할을 본다
    other = ProjectRigs(LocalProjectFiles(proj.parent), _io, lib)
    assert dict(other.get("rig_a").config.roles)[pid] == role


def test_project_import_registers_globally_and_is_idempotent(env):
    lib, rigs, *_ = env
    a = rigs.import_rig(FULL_RIG, "rig_b")
    assert lib.rigs.exists("rig_b") and rigs.import_rig(FULL_RIG, "rig_b").model.sha256 == a.model.sha256
    with pytest.raises(MatfitError):
        rigs.import_rig(STANDIN, "rig_b")


def test_legacy_project_copy_wins_and_migrates(env):
    lib, rigs, root, proj, io = env
    legacy = RigService(LocalProjectFiles(proj), io)
    own = proj / "own.k"                                       # 라이브러리에 없는 원본(같은 원본이면 복사하지 않는다)
    own.write_bytes(b"$ own rig\n" + FULL_RIG.read_bytes())
    legacy.import_rig(own, "old_rig")
    legacy.import_rig(STANDIN, "clash")
    lib.register("rig", FULL_RIG, "clash")                     # 같은 ID, 다른 원본
    assert rigs.origin("old_rig") == "project" and rigs.origin("clash") == "project"
    items = {m.rig_id: m for m in rigs.migrate_to_library()}
    assert items["old_rig"].status == "copied" and lib.rigs.exists("old_rig")
    assert items["clash"].status == "renamed" and lib.rigs.exists(items["clash"].library_id)
    assert (proj / "inputs/fixtures/old_rig/rig.k").exists()              # 원본 유지
    again = {m.rig_id: m.status for m in rigs.migrate_to_library()}
    assert again == {"old_rig": "same", "clash": "same"}
    assert rigs.get("clash").model.sha256 == legacy.get("clash").model.sha256   # 프로젝트 복사본 우선


def test_migrate_skips_copy_when_library_has_same_source_under_another_id(env):
    """원본 sha256이 같은 시험기가 라이브러리에 있으면 다른 ID라도 복사하지 않는다(단계 25 §6, `add_variant` 사본이
    라이브러리를 늘리지 않게). 프로젝트 복사본은 그대로 쓴다."""
    lib, rigs, root, proj, io = env
    lib.register("rig", FULL_RIG, "rig_a")
    legacy = RigService(LocalProjectFiles(proj), io)
    legacy.import_rig(FULL_RIG, "old_rig")
    [item] = rigs.migrate_to_library()
    assert (item.rig_id, item.library_id, item.status) == ("old_rig", "rig_a", "same")
    assert not (root / "rigs/old_rig").exists() and rigs.origin("old_rig") == "project"


def test_base_fix_reaches_overlays_and_project_copies_saved_before_it(env, monkeypatch):
    """밑면 구속이 생기기 전에 저장한 프로젝트 덮어쓰기(`inputs/rig_refs`)와 시험기 사본(`inputs/fixtures`)도 읽을 때 채운다."""
    lib, rigs, _r, proj, io = env
    fix = ((10007, "slide"), (6534842, "all"))
    monkeypatch.setattr(rig_service, "default_base_fix", lambda _m: ())
    lib.ensure_builtin("chit_standin", STANDIN)
    rigs.set_interface("chit_standin", replace(rigs.get("chit_standin").config.interface, mount_center=(1.0, 2.0, 3.0)))
    RigService(LocalProjectFiles(proj), io).import_rig(STANDIN, "copy")
    texts = [(proj / p).read_text(encoding="utf-8") for p in ("inputs/rig_refs/chit_standin.json", "inputs/fixtures/copy/rig.json")]
    assert not any("base_fix" in t for t in texts)
    assert rigs.get("chit_standin").config.interface.base_fix == rigs.get("copy").config.interface.base_fix == ()
    monkeypatch.undo()
    assert rigs.origin("chit_standin") == "builtin" and rigs.origin("copy") == "project"
    for rid, center in (("chit_standin", (1.0, 2.0, 3.0)), ("copy", rigs.get("copy").config.interface.mount_center)):
        itf = rigs.get(rid).config.interface
        assert (itf.base_fix, itf.mount_center) == (fix, center)
        assert b"*BOUNDARY_SPC_NODE" in io.write_fixed(*rigs.source(rid), rigs.get(rid).config)[0]
    # 다른 설정에 맞추기: 구속 칸이 없는 예전 설정도 같은 설정으로 본다
    old = replace(rigs.get("copy").config, interface=replace(rigs.get("copy").config.interface, base_fix=()))
    assert rigs.match_config(old, ()).action == "same" and rigs.apply_config(old, "copy").config.interface.base_fix == fix
