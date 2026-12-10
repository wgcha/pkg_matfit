"""단계 8 Q5: 시험 레시피 초안·확정·로드(가짜 RigKeywordIO, 계약 stage8-chit.md §Q5)."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.application.ports import CardContext, RigFixedReport
from ap_pkg_matfit.application.rig_recipes import (
    RigRecipeService, card_context_for, confirmed_hashes, load_recipe, snapshot_dir,
)
from ap_pkg_matfit.application.rig_service import RigService
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.chit_spec import recipe_hash
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import read_rig

STANDIN = Path(__file__).resolve().parents[2] / "src" / "ap_pkg_matfit" / "resources" / "rigs" / "chit_standin" / "rig.k"
PKG = PackageSpec("pkg_pop", 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))


class FakeIO:
    """read는 실제 판독기, write_fixed·write_model은 결정적 가짜 바이트(호출 횟수 기록)."""

    def __init__(self, model: bool = True) -> None:
        self.model = model
        self.calls: list[str] = []

    def read(self, data, name, includes=None):  # noqa: ANN001
        return read_rig(data, name, includes or {})

    def write_fixed(self, data, includes, config):  # noqa: ANN001
        self.calls.append("write_fixed")
        out = b"$ fake rig_fixed\n" + sha256_bytes(data).encode() + b"\n" + content_hash(config.roles).encode()
        return out, RigFixedReport(sha256_bytes(data), sha256_bytes(out), content_hash(config.roles), (), ())

    def write_model(self, recipe, mesh, mid_map):  # noqa: ANN001
        self.calls.append("write_model")
        if not self.model:
            raise NotImplementedError("Q4 없음")
        return f"$ fake model {mesh.fingerprint()} {mid_map}\n".encode()


class CountingFiles(LocalProjectFiles):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.writes: list[str] = []

    def write_bytes_atomic(self, rel, data, kind, format_version=1):  # noqa: ANN001
        self.writes.append(rel)
        return super().write_bytes_atomic(rel, data, kind, format_version)

    def write_json_atomic(self, rel, obj, kind):  # noqa: ANN001
        self.writes.append(rel)
        return super().write_json_atomic(rel, obj, kind)


class _Manifest:
    def __init__(self, pkg: PackageSpec) -> None:
        self.pkg = pkg

    def package(self, pid: str) -> PackageSpec | None:
        return self.pkg if pid == self.pkg.package_id else None


class FakeProjects:
    def __init__(self, pkg: PackageSpec = PKG) -> None:
        self.pkg = pkg

    def load(self) -> _Manifest:
        return _Manifest(self.pkg)


@pytest.fixture()
def env(tmp_path):
    files = CountingFiles(tmp_path / "proj")
    io = FakeIO()
    rigs = RigService(files, io)
    rigs.import_rig(STANDIN, "standin")
    projects = FakeProjects()
    svc = RigRecipeService(files, rigs, io, projects)
    return files, io, rigs, projects, svc


def _save(svc: RigRecipeService, rid: str = "rc"):
    d = svc.new_draft(rid, "standin", "pkg_pop", "compression", "rear")
    svc.save_draft(d)
    return d


def test_generate_writes_nothing_and_passes(env):
    files, _io, _rigs, _p, svc = env
    d = svc.new_draft("rc", "standin", "pkg_pop", "compression", "rear")
    n = len(files.writes)
    pv = svc.generate(d)
    assert len(files.writes) == n
    assert pv.ok and all(c.passed for c in pv.checks)
    assert all(getattr(pv.ids, k) > 0 for k in ("node", "element", "part", "mid", "secid", "set", "contact"))
    assert pv.rig_scene.quads.shape[0] > 0 or pv.rig_scene.boxes


def test_hash_independent_of_recipe_id(env):
    _f, _io, _rigs, _p, svc = env
    _save(svc, "first")
    _save(svc, "second")
    a, b = svc.confirm("first"), svc.confirm("second")
    assert a.recipe_hash == b.recipe_hash and a.recipe_id != b.recipe_id
    assert a.recipe_hash == recipe_hash(a.rig, a.rig_fixed_sha256, a.package_geometry_hash, a.chit, a.ids)
    raw = json.dumps(_f.read_json(f"{snapshot_dir('first', a.recipe_hash)}/recipe.json"))
    assert "utc" not in raw and "created" not in raw          # 시각 없음
    assert snapshot_dir("first", a.recipe_hash).endswith(a.recipe_hash[:12])


def test_reconfirm_same_draft_writes_nothing(env):
    files, _io, _rigs, _p, svc = env
    _save(svc)
    r1 = svc.confirm("rc")
    assert r1.model_sha256 and r1.ids.mid > 0
    n = len(files.writes)
    r2 = svc.confirm("rc")
    assert len(files.writes) == n          # 같은 해시 폴더 → 쓰기 없음
    assert r2 == r1
    assert confirmed_hashes(files, "rc") == (r1.recipe_hash,)
    s = svc.list()
    assert [(x.recipe_id, x.latest_hash, x.has_draft) for x in s] == [("rc", r1.recipe_hash, True)]


def test_dimension_change_new_folder(env):
    files, _io, _rigs, _p, svc = env
    d = _save(svc)
    r1 = svc.confirm("rc")
    pcb = replace(d.chit.pcb, thickness_mm=d.chit.pcb.thickness_mm + 0.2)
    svc.save_draft(replace(d, chit=replace(d.chit, pcb=pcb)))
    r2 = svc.confirm("rc")
    assert r2.recipe_hash != r1.recipe_hash
    assert snapshot_dir("rc", r1.recipe_hash) != snapshot_dir("rc", r2.recipe_hash)
    assert confirmed_hashes(files, "rc") == (r1.recipe_hash, r2.recipe_hash)
    assert svc.confirmed("rc").recipe_hash == r2.recipe_hash          # None = 최신
    assert svc.confirmed("rc", r1.recipe_hash) == r1                  # 옛 스냅샷도 그대로


def test_tampered_snapshot_hash_mismatch(env, tmp_path):
    files, _io, _rigs, _p, svc = env
    _save(svc)
    r = svc.confirm("rc")
    base = tmp_path / "proj" / Path(*snapshot_dir("rc", r.recipe_hash).split("/"))
    p = base / "recipe.json"
    orig = p.read_bytes()
    data = json.loads(orig)
    data["chit"]["pcb"]["thickness_mm"] = 1.5
    p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        load_recipe(files, "rc", r.recipe_hash)
    assert e.value.code == ErrorCode.HASH_MISMATCH
    # confirmed.json의 sha 기록이 없어도 재해시로 잡는다
    (base.parent / "confirmed.json").unlink()
    with pytest.raises(MatfitError) as e:
        load_recipe(files, "rc", r.recipe_hash)
    assert e.value.code == ErrorCode.HASH_MISMATCH
    p.write_bytes(orig)
    load_recipe(files, "rc", r.recipe_hash)
    (base / "rig_fixed.k").write_bytes(b"changed")
    with pytest.raises(MatfitError) as e:
        load_recipe(files, "rc", r.recipe_hash)
    assert e.value.code == ErrorCode.HASH_MISMATCH


def test_missing_snapshot_not_found(env):
    files, *_ = env
    with pytest.raises(MatfitError) as e:
        load_recipe(files, "rc", "0" * 64)
    assert e.value.code == ErrorCode.NOT_FOUND


def test_card_context_for():
    base = CardContext("mock@1", U.REQUIRED_UNIT_SYSTEM, (("die", 1), ("emc", 2)))
    assert card_context_for(base, None) is base

    class _R:
        ids = type("I", (), {"mid": 9_000_001})()

    ctx = card_context_for(base, _R())  # type: ignore[arg-type]
    assert ctx.mid_map == (("die", 9_000_001), ("emc", 9_000_002))
    assert ctx.mid_range == (9_000_001, 9_000_100)
    assert ctx.solver_ref == "mock@1" and ctx.unit_system == base.unit_system


def test_save_draft_errors(env):
    _f, _io, _rigs, _p, svc = env
    d = svc.new_draft("rc", "standin", "pkg_pop", "compression", "rear")
    with pytest.raises(MatfitError) as e:
        svc.save_draft(replace(d, chit=replace(d.chit, pcb=replace(d.chit.pcb, thickness_mm=-1.0))))
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        svc.save_draft(replace(d, rig=replace(d.rig, roles=d.rig.roles[1:])))
    assert e.value.code == ErrorCode.INVALID_INPUT and any(i.path == "rig.roles" for i in e.value.issues)
    mount = d.rig.interface.mount_pid
    roles = tuple((p, "drop" if p == mount else r) for p, r in d.rig.roles)
    with pytest.raises(MatfitError) as e:
        svc.save_draft(replace(d, rig=replace(d.rig, roles=roles)))
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        svc.save_draft(replace(d, package_id="nope"))
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        svc.draft("never")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_confirm_mesh_check_failure(env):
    _f, _io, _rigs, _p, svc = env
    d = svc.new_draft("rc", "standin", "pkg_pop", "compression", "rear")
    svc.save_draft(replace(d, chit=replace(d.chit, mesh=replace(d.chit.mesh, max_aspect_ratio=1.0001))))
    with pytest.raises(MatfitError) as e:
        svc.confirm("rc")
    assert e.value.code == ErrorCode.MESH_INVALID
    assert any(i.path == "aspect_ratio" for i in e.value.issues)
    assert svc.list()[0].confirmed == ()


def test_confirm_without_model_writer(tmp_path):
    files = CountingFiles(tmp_path / "proj")
    io = FakeIO(model=False)
    rigs = RigService(files, io)
    rigs.import_rig(STANDIN, "standin")
    svc = RigRecipeService(files, rigs, io, FakeProjects())
    _save(svc)
    r = svc.confirm("rc")
    assert r.model_sha256 == "" and "write_model" in io.calls
    assert not files.exists(f"{snapshot_dir('rc', r.recipe_hash)}/model.k")
    assert load_recipe(files, "rc", r.recipe_hash) == r
