"""CHIT 시험 레시피(방법) 저장·조합 확정·로드(가짜 RigKeywordIO, 계약 stage8-chit.md §Q5 → 단계 18 조합 API).
판독은 조합 확정본만 받는다(method_id 없는 v1 확정본 → INVALID_STATE, 계약 stage18d3 §1.2)."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.application.ports import CardContext, RigFixedReport
from ap_pkg_matfit.application.recipe_combos import combo_id
from ap_pkg_matfit.application.rig_recipes import (
    RigRecipeService, card_context_for, confirmed_hashes, load_recipe, snapshot_dir,
)
from ap_pkg_matfit.application.rig_service import RigService
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft, recipe_hash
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
    cases = ()

    def __init__(self, pkg: PackageSpec) -> None:
        self.pkg = pkg
        self.packages = (pkg,)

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


RC = combo_id("rc", "pkg_pop")         # "rc--pkg_pop"


def _save(svc: RigRecipeService, mid: str = "rc"):
    m = svc.new_method(mid, "standin", "compression", "rear", applies_to=("pkg_pop",))
    svc.save_method(m)
    return svc.method(mid)


def test_generate_writes_nothing_and_passes(env):
    files, _io, _rigs, _p, svc = env
    _save(svc)
    n = len(files.writes)
    pv = svc.generate_combo("rc", "pkg_pop")
    assert len(files.writes) == n
    assert pv.ok and all(c.passed for c in pv.checks)
    assert all(getattr(pv.ids, k) > 0 for k in ("node", "element", "part", "mid", "secid", "set", "contact"))
    assert pv.rig_scene.quads.shape[0] > 0 or pv.rig_scene.boxes


def test_hash_independent_of_recipe_id(env):
    _f, _io, _rigs, _p, svc = env
    _save(svc, "first")
    _save(svc, "second")
    a, b = svc.confirm_combo("first", "pkg_pop"), svc.confirm_combo("second", "pkg_pop")
    assert a.recipe_hash == b.recipe_hash and a.recipe_id != b.recipe_id
    assert (a.recipe_id, a.method_id) == ("first--pkg_pop", "first")
    assert a.recipe_hash == recipe_hash(a.rig, a.rig_fixed_sha256, a.package_geometry_hash, a.chit, a.ids)
    raw = json.dumps(_f.read_json(f"{snapshot_dir(a.recipe_id, a.recipe_hash)}/recipe.json"))
    assert "utc" not in raw and "created" not in raw          # 시각 없음
    assert snapshot_dir(a.recipe_id, a.recipe_hash).endswith(a.recipe_hash[:12])


def test_reconfirm_same_method_writes_nothing(env):
    files, _io, _rigs, _p, svc = env
    _save(svc)
    r1 = svc.confirm_combo("rc", "pkg_pop")
    assert r1.model_sha256 and r1.ids.mid > 0
    n = len(files.writes)
    r2 = svc.confirm_combo("rc", "pkg_pop")
    assert len(files.writes) == n          # 같은 해시 폴더 → 쓰기 없음
    assert r2 == r1
    assert confirmed_hashes(files, RC) == (r1.recipe_hash,)
    assert svc.methods() == ("rc",)
    st = svc.combo_status("rc", "pkg_pop")
    assert (st.combo_id, st.state, st.recipe_hash) == (RC, "확정", r1.recipe_hash)


@pytest.mark.parametrize("lost", ["list", "cut", "index"])
def test_reconfirm_restores_a_lost_list(env, monkeypatch, lost):
    """확정 목록을 잃거나(`list`) `recipe.json`만 쓰고 끊긴(`cut`) 뒤, 목록 파일에서만 빠진(`index`) 뒤 다시 확정하면
    확정본은 새로 쓰지 않고 목록만 돌아온다."""
    files, io, _rigs, _p, svc = env
    _save(svc)
    if lost == "cut":
        write = files.write_json_atomic

        def cut(rel, obj, kind):  # noqa: ANN001, ANN202
            if rel.endswith("confirmed.json"):
                raise OSError("끊김")
            return write(rel, obj, kind)
        with monkeypatch.context() as mp:
            mp.setattr(files, "write_json_atomic", cut)
            with pytest.raises(OSError):
                svc.confirm_combo("rc", "pkg_pop")
    else:
        svc.confirm_combo("rc", "pkg_pop")
        files.write_json_atomic("test_recipes/index.json", {"recipes": [], "methods": ["rc"]}, kind="rig_recipe_index")
        if lost == "list":
            (files.root / "test_recipes" / RC / "confirmed.json").unlink()
    if lost != "index":
        assert svc.combo_status("rc", "pkg_pop").state == "미확정"
    n, models = len(files.writes), io.calls.count("write_model")
    r = svc.confirm_combo("rc", "pkg_pop")
    assert svc.combo_status("rc", "pkg_pop").state == "확정" and confirmed_hashes(files, RC) == (r.recipe_hash,)
    assert svc.confirmed(RC) == r and files.read_json("test_recipes/index.json")["recipes"] == [RC]
    want = [f"test_recipes/{RC}/confirmed.json", "test_recipes/index.json"][lost == "index":]
    assert list(dict.fromkeys(files.writes[n:])) == want and io.calls.count("write_model") == models


def test_latest_is_the_one_confirmed_last(env):
    """A → B → A로 되돌려 확정하면 A가 최신이다. 다른 확정본의 값으로 확정하는 S9(source)는 순서를 바꾸지 않는다."""
    files, _io, _rigs, _p, svc = env
    m = _save(svc)
    a = svc.confirm_combo("rc", "pkg_pop")
    svc.save_method(replace(m, chit=replace(m.chit, tip=replace(m.chit.tip, initial_gap_mm=0.02))))
    b = svc.confirm_combo("rc", "pkg_pop")
    svc.confirm_combo("rc", "pkg_pop", source=m)
    assert confirmed_hashes(files, RC) == (a.recipe_hash, b.recipe_hash)
    svc.save_method(m)
    assert svc.confirm_combo("rc", "pkg_pop") == a and svc.confirmed(RC) == a
    assert confirmed_hashes(files, RC) == (b.recipe_hash, a.recipe_hash)
    n = len(files.writes)
    svc.confirm_combo("rc", "pkg_pop")
    assert len(files.writes) == n


def test_dimension_change_new_folder(env):
    files, _io, _rigs, _p, svc = env
    m = _save(svc)
    r1 = svc.confirm_combo("rc", "pkg_pop")
    pcb = replace(m.chit.pcb, thickness_mm=m.chit.pcb.thickness_mm + 0.2)
    svc.save_method(replace(m, chit=replace(m.chit, pcb=pcb)))
    assert svc.combo_status("rc", "pkg_pop").state == "재확정 필요"
    r2 = svc.confirm_combo("rc", "pkg_pop")
    assert r2.recipe_hash != r1.recipe_hash
    assert snapshot_dir(RC, r1.recipe_hash) != snapshot_dir(RC, r2.recipe_hash)
    assert confirmed_hashes(files, RC) == (r1.recipe_hash, r2.recipe_hash)
    assert svc.confirmed(RC).recipe_hash == r2.recipe_hash          # None = 최신
    assert svc.confirmed(RC, r1.recipe_hash) == r1                  # 옛 스냅샷도 그대로


def test_tampered_snapshot_hash_mismatch(env, tmp_path):
    files, _io, _rigs, _p, svc = env
    _save(svc)
    r = svc.confirm_combo("rc", "pkg_pop")
    base = tmp_path / "proj" / Path(*snapshot_dir(RC, r.recipe_hash).split("/"))
    p = base / "recipe.json"
    orig = p.read_bytes()
    data = json.loads(orig)
    data["chit"]["pcb"]["thickness_mm"] = 1.5
    p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        load_recipe(files, RC, r.recipe_hash)
    assert e.value.code == ErrorCode.HASH_MISMATCH
    # confirmed.json의 sha 기록이 없어도 재해시로 잡는다
    (base.parent / "confirmed.json").unlink()
    with pytest.raises(MatfitError) as e:
        load_recipe(files, RC, r.recipe_hash)
    assert e.value.code == ErrorCode.HASH_MISMATCH
    p.write_bytes(orig)
    load_recipe(files, RC, r.recipe_hash)
    (base / "rig_fixed.k").write_bytes(b"changed")
    with pytest.raises(MatfitError) as e:
        load_recipe(files, RC, r.recipe_hash)
    assert e.value.code == ErrorCode.HASH_MISMATCH


def test_loader_accepts_combo_snapshots_only(env, tmp_path):
    """엄격한 판독(§1.2): method_id 없는 확정본(v1) → INVALID_STATE "조합 확정본이 아니다(v1 확정본)",
    방법 × PKG가 폴더 조합 ID와 다름 → HASH_MISMATCH. 방법 없이 확정(`_confirm(…, "")`)도 거절한다."""
    files, _io, _rigs, _p, svc = env
    _save(svc)
    r = svc.confirm_combo("rc", "pkg_pop")
    base = tmp_path / "proj" / Path(*snapshot_dir(RC, r.recipe_hash).split("/"))
    (base.parent / "confirmed.json").unlink()                 # 기록 sha 없이 recipe.json 내용만 본다
    p = base / "recipe.json"
    orig = json.loads(p.read_bytes())
    p.write_text(json.dumps({**orig, "method_id": ""}), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        load_recipe(files, RC, r.recipe_hash)
    assert e.value.code == ErrorCode.INVALID_STATE
    assert "PKG별 확정 모델이 아니다(v1 확정 모델)" in e.value.message and "recipe.json" in e.value.message
    p.write_text(json.dumps({**orig, "method_id": "other"}), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        load_recipe(files, RC, r.recipe_hash)
    assert e.value.code == ErrorCode.HASH_MISMATCH and "시험 모델 이름 불일치" in e.value.message
    m = svc.method("rc")
    with pytest.raises(MatfitError) as e:
        svc._confirm(RigRecipeDraft("solo", m.rig, "pkg_pop", m.chit, m.ids), "")  # noqa: SLF001
    assert e.value.code == ErrorCode.INVALID_STATE and "confirm_combo" in e.value.message
    assert confirmed_hashes(files, "solo") == ()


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


def test_save_method_errors(env):
    _f, _io, _rigs, _p, svc = env
    m = svc.new_method("rc", "standin", "compression", "rear", applies_to=("pkg_pop",))
    # CHIT 사양 값은 PKG마다 검사한다: 방법 저장은 되고, 검사(method_issues)·조합 확정이 거절한다
    svc.save_method(replace(m, chit=replace(m.chit, pcb=replace(m.chit.pcb, thickness_mm=-1.0))))
    assert any(i.severity == "error" and i.path.startswith("applies_to.pkg_pop.") for i in svc.method_issues("rc"))
    with pytest.raises(MatfitError) as e:
        svc.confirm_combo("rc", "pkg_pop")
    assert e.value.code == ErrorCode.INVALID_INPUT
    svc.delete_method("rc")
    with pytest.raises(MatfitError) as e:
        svc.save_method(replace(m, rig=replace(m.rig, roles=m.rig.roles[1:])))
    assert e.value.code == ErrorCode.INVALID_INPUT and any(i.path == "rig.roles" for i in e.value.issues)
    mount = m.rig.interface.mount_pid
    roles = tuple((p, "drop" if p == mount else r) for p, r in m.rig.roles)
    with pytest.raises(MatfitError) as e:
        svc.save_method(replace(m, rig=replace(m.rig, roles=roles)))
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        svc.save_method(replace(m, applies_to=("nope",)))
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        svc.method("never")
    assert e.value.code == ErrorCode.NOT_FOUND
    assert svc.methods() == ()


def test_confirm_mesh_check_failure(env):
    files, _io, _rigs, _p, svc = env
    m = _save(svc)
    svc.save_method(replace(m, chit=replace(m.chit, mesh=replace(m.chit.mesh, max_aspect_ratio=1.0001))))
    with pytest.raises(MatfitError) as e:
        svc.confirm_combo("rc", "pkg_pop")
    assert e.value.code == ErrorCode.MESH_INVALID
    assert any(i.path == "aspect_ratio" for i in e.value.issues)
    assert confirmed_hashes(files, RC) == () and svc.combo_status("rc", "pkg_pop").state == "미확정"


def test_confirm_without_model_writer(tmp_path):
    files = CountingFiles(tmp_path / "proj")
    io = FakeIO(model=False)
    rigs = RigService(files, io)
    rigs.import_rig(STANDIN, "standin")
    svc = RigRecipeService(files, rigs, io, FakeProjects())
    _save(svc)
    r = svc.confirm_combo("rc", "pkg_pop")
    assert r.model_sha256 == "" and "write_model" in io.calls
    assert not files.exists(f"{snapshot_dir(RC, r.recipe_hash)}/model.k")
    assert load_recipe(files, RC, r.recipe_hash) == r
